from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import secrets
import time
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import (MetaData, Table, Column, String, Integer, Float, Text, JSON,
                        create_engine, select, update, insert, delete, event)

ACTIVE_JOB_STATES = ("queued", "running", "paused", "cancelling")
metadata = MetaData()
users = Table("platform_users", metadata, Column("id", String(40), primary_key=True),
              Column("username", String(100), unique=True, nullable=False), Column("password", Text, nullable=False),
              Column("role", String(20), nullable=False))
sessions = Table("platform_sessions", metadata, Column("hash", String(64), primary_key=True),
                 Column("owner", String(40), nullable=False), Column("csrf", String(64), nullable=False),
                 Column("expires", Float, nullable=False))
attempts = Table("platform_login_attempts", metadata, Column("key", String(64), primary_key=True),
                 Column("count", Integer, nullable=False), Column("start", Float, nullable=False))
workspaces = Table("platform_workspaces", metadata, Column("id", String(40), primary_key=True),
                   Column("owner", String(40), nullable=False, index=True), Column("name", String(120), nullable=False),
                   Column("revision", Integer, nullable=False), Column("payload", JSON, nullable=False),
                   Column("busy", String(40)), Column("created", Float, nullable=False))
jobs = Table("platform_jobs", metadata, Column("id", String(40), primary_key=True),
             Column("owner", String(40), nullable=False, index=True), Column("workspace", String(40), nullable=False),
             Column("operation", String(40), nullable=False), Column("args", JSON, nullable=False),
             Column("status", String(20), nullable=False), Column("progress", JSON, nullable=False),
             Column("result", JSON), Column("error", Text), Column("created", Float, nullable=False),
             Column("request_key", String(80), nullable=False),
             Column("finished", Float))
audit = Table("platform_audit", metadata, Column("id", String(40), primary_key=True),
              Column("owner", String(40)), Column("action", String(80)), Column("resource", String(40)),
              Column("time", Float, nullable=False))
runtime_jobs = Table("platform_runtime_jobs", metadata,
    Column("id", String(40), primary_key=True), Column("owner", String(40), nullable=False),
    Column("operation", String(40), nullable=False), Column("args", JSON, nullable=False),
    Column("status", String(20), nullable=False), Column("progress", JSON, nullable=False),
    Column("result", JSON), Column("error", JSON), Column("created", Float, nullable=False),
    Column("request_key", String(80), nullable=False), Column("finished", Float))
passwords = PasswordHasher()
dummy_hash = passwords.hash(secrets.token_urlsafe(32))


class Conflict(ValueError):
    pass


class RateLimited(ValueError):
    pass


class Store:
    def __init__(self, url):
        self.engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30} if url.startswith("sqlite") else {}, pool_pre_ping=True)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def configure(connection, _):
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=FULL")

    def initialize(self):
        # Additive desktop migration: retain a consistent backup before changing schema.
        from sqlalchemy import inspect
        if self.engine.dialect.name == "sqlite" and "platform_jobs" in inspect(self.engine).get_table_names() and "platform_runtime_jobs" not in inspect(self.engine).get_table_names():
            import sqlite3
            from pathlib import Path
            from contextlib import closing
            database = Path(self.engine.url.database)
            target = database.with_name(database.name + ".before-runtime-jobs.bak")
            if not target.exists():
                with closing(sqlite3.connect(database)) as source, closing(sqlite3.connect(target)) as backup:
                    source.backup(backup)
        metadata.create_all(self.engine)

    def task(self, identity, owner=None):
        with self.engine.connect() as c:
            for table in (jobs, runtime_jobs):
                query = select(table).where(table.c.id == identity)
                if owner is not None: query = query.where(table.c.owner == owner)
                row = c.execute(query).mappings().first()
                if row is not None:return {"workspace":None, **dict(row)}
        raise LookupError("Task not found")

    def pending(self, status):
        with self.engine.connect() as c:
            records=[]
            for table in (jobs,runtime_jobs):
                records.extend(c.execute(select(table.c.id,table.c.created).where(table.c.status == status)).all())
        return [row.id for row in sorted(records,key=lambda row:row.created)]

    @contextmanager
    def transaction(self):
        with self.engine.connect() as connection:
            if self.engine.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                connection.begin()
            try:
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def account(self, username, password, role="user", reset=False):
        username = username.strip().casefold()
        if not 1 <= len(username) <= 100 or len(password) < 12 or role not in ("user", "admin"):
            raise ValueError("Username required; password must have at least 12 characters")
        with self.transaction() as c:
            found = c.execute(select(users).where(users.c.username == username)).mappings().first()
            if found and not reset:
                raise Conflict("Account already exists")
            identity = found["id"] if found else uuid.uuid4().hex
            if found:
                c.execute(update(users).where(users.c.id == identity).values(password=passwords.hash(password)))
                c.execute(delete(sessions).where(sessions.c.owner == identity))
            else:
                c.execute(insert(users).values(id=identity, username=username, password=passwords.hash(password), role=role))
            self.record(c, identity, "password_reset" if reset else "account_create", identity)
        return identity

    def login(self, username, password, client):
        key = hashlib.sha256(client.encode()).hexdigest()
        now = time.time()
        with self.transaction() as c:
            previous = c.execute(select(attempts).where(attempts.c.key == key)).mappings().first()
            if previous and now-previous["start"] < 60 and previous["count"] >= 10:
                raise RateLimited("Too many login attempts; retry later")
            if not previous or now-previous["start"] >= 60:
                c.execute(delete(attempts).where(attempts.c.key == key))
                c.execute(insert(attempts).values(key=key, count=1, start=now))
            else:
                c.execute(update(attempts).where(attempts.c.key == key).values(count=attempts.c.count+1))
            user = c.execute(select(users).where(users.c.username == username.strip().casefold())).mappings().first()
        try:
            valid = passwords.verify(user["password"] if user else dummy_hash, password)
        except VerificationError:
            valid = False
        if not user or not valid:
            return None
        token, csrf = secrets.token_urlsafe(48), secrets.token_hex(24)
        with self.transaction() as c:
            c.execute(delete(sessions).where(sessions.c.expires < now))
            c.execute(insert(sessions).values(hash=self.digest(token), owner=user["id"], csrf=csrf, expires=now+8*3600))
            self.record(c, user["id"], "login", user["id"])
        return dict(token=token, csrf=csrf, id=user["id"], username=user["username"], role=user["role"])

    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def session(self, token):
        with self.engine.connect() as c:
            found = c.execute(select(sessions, users.c.username, users.c.role).join(users, users.c.id == sessions.c.owner)
                              .where(sessions.c.hash == self.digest(token), sessions.c.expires > time.time())).mappings().first()
            return dict(found) if found else None

    @staticmethod
    def record(c, owner, action, resource):
        c.execute(insert(audit).values(id=uuid.uuid4().hex, owner=owner, action=action, resource=resource, time=time.time()))

    @staticmethod
    def workspace(c, identity, owner):
        row = c.execute(select(workspaces).where(workspaces.c.id == identity, workspaces.c.owner == owner).with_for_update()).mappings().first()
        if row is None:
            raise LookupError("Workspace not found")
        return dict(row)

    @staticmethod
    def writable(row, revision):
        if row["revision"] != revision:
            raise Conflict("Workspace changed; reload before modifying")
        if row["busy"]:
            raise Conflict("Workspace has an unfinished task")

    def pause_gpu(self, job_id, error, expires_at):
        with self.transaction() as c:
            job = c.execute(select(jobs).where(jobs.c.id == job_id).with_for_update()).mappings().one()
            if job["status"] != "running" or job["args"].get("device") != "gpu:0":
                return False
            progress = dict(job["progress"], paused_until=expires_at)
            c.execute(update(jobs).where(jobs.c.id == job_id).values(status="paused", progress=progress, error=error))
            self.record(c, job["owner"], "job_paused", job_id)
            return True

    def control_gpu_task(self, job_id, owner, action):
        with self.transaction() as c:
            job = c.execute(select(jobs).where(jobs.c.id == job_id, jobs.c.owner == owner).with_for_update()).mappings().first()
            if job is None:
                raise LookupError("Task not found")
            if job["status"] != "paused":
                raise Conflict("仅能操作已暂停的独显任务。")
            progress = dict(job["progress"])
            if action == "retry" and progress.get("paused_until", 0) <= time.time():
                raise Conflict("等待已超时，请重新开始识别。")
            progress.pop("paused_until", None)
            values = dict(status="running" if action == "retry" else "cancelling", progress=progress, error=None)
            c.execute(update(jobs).where(jobs.c.id == job_id).values(**values))
            self.record(c, owner, "job_" + values["status"], job_id)
            return {**job, **values}

    def finish(self, job_id, status, payload=None, result=None, error=None):
        with self.transaction() as c:
            runtime = c.execute(select(runtime_jobs.c.id).where(runtime_jobs.c.id == job_id)).first()
            if runtime:
                c.execute(update(runtime_jobs).where(runtime_jobs.c.id == job_id,runtime_jobs.c.status.in_(["queued","running"])).values(status=status,result=result,error=error,finished=time.time()))
                self.record(c,None,"runtime_job_"+status,job_id)
                return
            job = c.execute(select(jobs).where(jobs.c.id == job_id).with_for_update()).mappings().one()
            if job["status"] not in ACTIVE_JOB_STATES:
                return
            values = dict(busy=None)
            if payload is not None:
                # Revision is monotonic even if legacy helpers increment it several times.
                row = self.workspace(c, job["workspace"], job["owner"])
                payload["revision"] = max(row["revision"]+1, payload["revision"])
                values.update(payload=payload, revision=payload["revision"])
            c.execute(update(workspaces).where(workspaces.c.id == job["workspace"], workspaces.c.busy == job_id).values(**values))
            c.execute(update(jobs).where(jobs.c.id == job_id).values(status=status, result=result, error=error, finished=time.time()))
            self.record(c, job["owner"], f"job_{status}", job_id)

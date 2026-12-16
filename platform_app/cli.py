import argparse
import getpass
import json
import os
import socket
import sys

from .config import Settings, isolate_runtime
from .store import Store


def main():
    if sys.argv[1:2] == ['gpu-helper']:
        from .gpu_component import command
        raise SystemExit(command(sys.argv[2:]))
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["serve","execute","account","reset-password","worker","init-db"])
    parser.add_argument("value",nargs="?")
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--admin",action="store_true")
    args=parser.parse_args()
    settings=Settings.environment()
    if settings.mode == "desktop" and sys.platform == "win32":
        if args.command == "serve" and os.environ.get("INVOICE_DESKTOP_OWNER_PID"):
            from .windows_process import watch_owner
            watch_owner(int(os.environ["INVOICE_DESKTOP_OWNER_PID"]))
        elif args.command == "execute" and os.environ.get("INVOICE_DISPATCHER_PID"):
            from .windows_process import attach_job, watch_owner
            attach_job()
            watch_owner(int(os.environ["INVOICE_DISPATCHER_PID"]))
    settings.initialize();isolate_runtime(settings)
    store=Store(settings.database)
    if args.command=="init-db":
        from alembic.config import Config
        from alembic import command
        command.upgrade(Config("alembic.ini"),"head")
    elif args.command in ("account","reset-password"):
        if not args.value:parser.error("Username required")
        password=getpass.getpass("Password (12+ characters): ")
        if password!=getpass.getpass("Repeat passphrase: "):raise ValueError("Passwords differ")
        store.account(args.value,password,"admin" if args.admin else "user",reset=args.command=="reset-password")
        print("Account updated")
    elif args.command=="execute":
        from .tasks import execute
        execute(args.value)
    elif args.command=="worker":
        from rq import Worker,Queue
        from redis import Redis
        # Exactly one worker container/process is configured in the supplied deployment.
        connection=Redis.from_url(settings.redis)
        Worker([Queue("invoice",connection=connection)],connection=connection).work()
    else:
        import uvicorn
        from .api import create_app
        host="0.0.0.0" if settings.mode=="server" else "127.0.0.1"
        sock=socket.socket();sock.bind((host,args.port));sock.listen(128)
        if settings.mode=="desktop":
            from dataclasses import replace
            settings=replace(settings,origin=f"http://127.0.0.1:{sock.getsockname()[1]}")
        app=create_app(settings)
        server=uvicorn.Server(uvicorn.Config(app,log_level="warning",access_log=False))
        app.state.shutdown=lambda:setattr(server,"should_exit",True)
        print(json.dumps({"port":sock.getsockname()[1]}),flush=True)
        server.run(sockets=[sock])


if __name__=="__main__":main()

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    root: Path
    database: str
    mode: str = "desktop"
    token: str = ""
    origin: str = "http://127.0.0.1:8765"
    redis: str = "redis://127.0.0.1:6379/0"
    file_limit: int = 100 * 1024**2
    batch_limit: int = 1024**3

    @classmethod
    def environment(cls):
        default = Path.home()/"InvoicePlatformSpikeData"
        root = Path(os.environ.get("INVOICE_DATA_ROOT", default)).resolve()
        mode = os.environ.get("INVOICE_MODE", "desktop")
        if mode not in ("desktop", "server"):
            raise ValueError("Invalid INVOICE_MODE")
        database = os.environ.get("INVOICE_DATABASE_URL", f"sqlite:///{(root/'platform.sqlite3').as_posix()}")
        token = os.environ.get("INVOICE_DESKTOP_TOKEN", "")
        origin = os.environ.get("INVOICE_ORIGIN", "http://127.0.0.1:8765")
        if mode == "desktop" and len(token) < 32:
            raise ValueError("Desktop mode requires a random INVOICE_DESKTOP_TOKEN")
        if mode == "server" and (not database.startswith("postgresql") or not origin.startswith("https://")):
            raise ValueError("Server mode requires PostgreSQL and an HTTPS INVOICE_ORIGIN")
        source = Path(__file__).resolve().parents[1]
        if root == source or root.is_relative_to(source):
            raise ValueError("Runtime data must be outside the code repository")
        return cls(root, database, mode, token, origin, os.environ.get("INVOICE_REDIS_URL", "redis://127.0.0.1:6379/0"),
                   int(os.environ.get("INVOICE_FILE_LIMIT", 100*1024**2)),
                   int(os.environ.get("INVOICE_BATCH_LIMIT", 1024**3)))

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        for directory in ("workspaces", "models", "logs", "tmp", "settings"):
            (self.root/directory).mkdir(exist_ok=True)


def isolate_runtime(settings):
    # Only this new process is changed. Legacy processes and user settings stay intact.
    os.environ["LOCALAPPDATA"] = str(settings.root/"settings")
    os.environ["INVOICE_MODELS_DIR"] = str(settings.root/"models")
    os.environ["INVOICE_DATA_ROOT"] = str(settings.root)

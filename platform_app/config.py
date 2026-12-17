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

    @property
    def model_target(self):
        shared = os.environ.get("INVOICE_SHARED_MODELS") if self.mode == "desktop" else None
        return Path(shared) if shared else self.root / "models"

    @property
    def model_source(self):
        if self.mode == "desktop" and os.environ.get("INVOICE_BUNDLED_MODELS") and os.environ.get("INVOICE_MODELS_DIR"):
            return Path(os.environ["INVOICE_MODELS_DIR"])
        return self.model_target

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        for directory in ("workspaces", "models", "logs", "tmp", "settings"):
            (self.root/directory).mkdir(exist_ok=True)


def isolate_runtime(settings):
    # Only this new process is changed. Legacy processes and user settings stay intact.
    os.environ["LOCALAPPDATA"] = str(settings.root/"settings")
    target = settings.model_target
    bundle = os.environ.get("INVOICE_BUNDLED_MODELS") if settings.mode == "desktop" else None
    if bundle and os.environ.get("INVOICE_OCR_BACKEND") == "onnx":
        target = Path(bundle)
    elif bundle and Path(bundle).is_dir():
        from order_date.model_manager import inspect_models
        for candidate in dict.fromkeys((target, settings.root / "models", Path(bundle))):
            if inspect_models(candidate).ready:
                target = candidate
                break
    os.environ["INVOICE_MODELS_DIR"] = str(target)
    os.environ["INVOICE_DATA_ROOT"] = str(settings.root)

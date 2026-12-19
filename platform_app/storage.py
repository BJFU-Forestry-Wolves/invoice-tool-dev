from pathlib import Path, PurePosixPath
import shutil
import uuid

from invoice_core.models import Workspace
from standalone.workflow import SUPPORTED_EXTENSIONS
from invoice_core.files import sha256_path


def safe_name(name):
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if not normalized or path.is_absolute() or ":" in normalized or any(p in ("..", ".") for p in normalized.split("/")):
        raise ValueError("Invalid relative file name")
    if len(path.name) > 180 or any(ord(ch) < 32 for ch in normalized):
        raise ValueError("Invalid file name")
    return path


class Storage:
    def __init__(self, root):
        self.root = root.resolve()

    def directory(self, identity):
        if len(identity) != 32 or any(c not in "0123456789abcdef" for c in identity):
            raise ValueError("Invalid workspace ID")
        return self.root/"workspaces"/identity

    def create(self, identity):
        directory = self.directory(identity)
        for part in ("input", "output", "downloads", "staging"):
            (directory/part).mkdir(parents=True, exist_ok=True)
        return Workspace(str(directory/"input"), str(directory/"output"), str(directory/"cache.sqlite3"))

    def original(self, identity, document):
        root = (self.directory(identity)/"input").resolve()
        for value in document.paths:
            path = Path(value).resolve()
            if path.is_relative_to(root) and path.is_file() and sha256_path(path) == document.file_hash:
                return path
        raise ValueError("Original missing or changed")

    def import_legacy(self, identity, payload):
        """Import a copy and relocate only hash-matched files already in our input root."""
        workspace = Workspace.from_payload(payload)
        fresh = self.create(identity)
        root = Path(fresh.input_root)
        by_hash = {}
        for path in root.rglob("*"):
            if path.is_file() and not path.is_symlink():
                by_hash.setdefault(sha256_path(path), []).append(str(path))
        for document in workspace.documents:
            document.paths = by_hash.get(document.file_hash, [])
            document.relocated_paths = []
            document.source_recovery = {}
        workspace.input_root, workspace.output_root, workspace.cache_path = fresh.input_root, fresh.output_root, fresh.cache_path
        # Existing domain rules handle missing sources and preserve recovery semantics.
        from invoice_core.review import verify_sources
        verify_sources(workspace)
        return workspace

    def portable(self,identity,payload):
        import copy
        value=copy.deepcopy(payload)
        root=(self.directory(identity)/"input").resolve()
        value.update(input_root="input",output_root="output",cache_path="cache.sqlite3")
        for document in value["documents"]:
            document["paths"]=["input/"+Path(p).resolve().relative_to(root).as_posix() for p in document["paths"] if Path(p).resolve().is_relative_to(root)]
            document["relocated_paths"]=[]
        return value

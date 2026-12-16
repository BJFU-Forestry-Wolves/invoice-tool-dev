"""Seekable, authenticated virtual ZIP over signed flat component parts."""
from bisect import bisect_right
from contextlib import ExitStack, contextmanager
import hashlib
import io
import os
import re
import stat
import zipfile

OFFLINE_PREFIX = "InvoicePlatformSpike-win32-x64/resources/offline-gpu/"
PART_NAME = re.compile(r"gpu-[a-z0-9-]+\.part[0-9]{3}")
MAX_RECIPE = 65536


class SplitZip(io.RawIOBase):
    def __init__(self, parts, offsets):
        self.parts = parts
        self.offsets = offsets
        self.position = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        if whence == io.SEEK_CUR:
            offset += self.position
        elif whence == io.SEEK_END:
            offset += self.offsets[-1]
        elif whence != io.SEEK_SET:
            raise ValueError("Invalid seek mode")
        if offset < 0:
            raise OSError("Negative archive offset")
        self.position = offset
        return offset

    def readinto(self, buffer):
        used = 0
        while used < len(buffer) and self.position < self.offsets[-1]:
            index = bisect_right(self.offsets, self.position) - 1
            stream = self.parts[index]
            offset = self.position - self.offsets[index]
            if stream.tell() != offset:
                stream.seek(offset)
            amount = min(len(buffer) - used, self.offsets[index + 1] - self.position)
            chunk = stream.read(amount)
            if len(chunk) != amount:
                raise ValueError("GPU_DIGEST")
            buffer[used:used + amount] = chunk
            self.position += amount
            used += amount
        return used


def managed_offline(directory):
    if directory.name != "offline-gpu" or directory.parent.name != "resources":
        return False
    program = directory.parent.parent
    if program.name != "InvoicePlatformWorkbench":
        return False
    try:
        for target in (directory, directory.parent, program, program / ".invoice-electron-install",
                       directory / "installed-source.txt"):
            info = target.lstat()
            if target.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
        return (program / ".invoice-electron-install").read_text(encoding="utf-8") == "InvoicePlatformWorkbench"
    except OSError:
        return False


@contextmanager
def bundle_lease(directory):
    if not managed_offline(directory) or os.name != "nt":
        yield
        return
    import msvcrt
    lock = directory / ".parts.lock"
    if lock.exists() or lock.is_symlink():
        info = lock.lstat()
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("GPU_SOURCE")
    with lock.open("ab+") as stream:
        stream.seek(0, io.SEEK_END)
        if not stream.tell():
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def reclaim_bundle(directory, recipe):
    """Remove only installer-owned copies after checking that their repair media remains valid."""
    if not managed_offline(directory):
        raise ValueError("GPU_SOURCE")
    receipt = (directory / "installed-source.txt").read_text(encoding="utf-8").splitlines()
    if len(receipt) != 2 or not re.fullmatch(r"[0-9a-f]{64}", receipt[1]):
        raise ValueError("GPU_SOURCE")
    from pathlib import Path
    archive = Path(receipt[0])
    if not archive.is_absolute() or archive.suffix.lower() != ".zip" or archive.resolve().is_relative_to(directory.parent.parent.resolve()):
        raise ValueError("GPU_SOURCE")
    with bundle_lease(directory), archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != receipt[1]:
            raise ValueError("GPU_DIGEST")
        from .gpu_component import digest
        freed = 0
        for part in recipe["parts"]:
            if not PART_NAME.fullmatch(part["name"]):
                raise ValueError("GPU_MANIFEST")
            target = directory / part["name"]
            try:
                info = target.lstat()
                if (stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        and info.st_size == part["bytes"] and digest(target) == part["sha256"]):
                    target.unlink()
                    freed += info.st_size
            except OSError:
                # A missing, protected or locked file remains recoverable from the original ZIP.
                continue
        return freed


@contextmanager
def signed_parts(source, recipe):
    entries = recipe["parts"]
    if not 1 <= len(entries) <= 40 or len({p["name"] for p in entries}) != len(entries):
        raise ValueError("GPU_MANIFEST")
    if any(not PART_NAME.fullmatch(part["name"]) or type(part["bytes"]) is not int or part["bytes"] <= 0
           for part in entries):
        raise ValueError("GPU_MANIFEST")
    with ExitStack() as files:
        files.enter_context(bundle_lease(source))
        archive = None if source.is_dir() else files.enter_context(zipfile.ZipFile(source))
        offsets, streams = [0], []
        whole = hashlib.sha256()
        for part in entries:
            length = part["bytes"]
            if archive:
                info = archive.getinfo(OFFLINE_PREFIX + part["name"])
                if info.compress_type != zipfile.ZIP_STORED or info.file_size != length:
                    raise ValueError("GPU_DIGEST")
                stream = files.enter_context(archive.open(info))
            else:
                file = source / part["name"]
                info = file.lstat()
                if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0)
                        & stat.FILE_ATTRIBUTE_REPARSE_POINT or info.st_size != length):
                    raise ValueError("GPU_DIGEST")
                stream = files.enter_context(file.open("rb"))
            checksum = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
                whole.update(chunk)
            if stream.tell() != length or checksum.hexdigest() != part["sha256"]:
                raise ValueError("GPU_DIGEST")
            streams.append(stream)
            offsets.append(offsets[-1] + length)
        if offsets[-1] != recipe["archiveBytes"] or whole.hexdigest() != recipe["sha256"]:
            raise ValueError("GPU_DIGEST")
        with io.BufferedReader(SplitZip(streams, offsets)) as bundle:
            yield bundle

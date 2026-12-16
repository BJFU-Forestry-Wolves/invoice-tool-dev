"""Make a verified portable Windows x64 ZIP that the Setup EXE can consume."""
import argparse
import hashlib
import re
import stat
import time
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


def create_archive(source, variant, version, destination, level=6):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Expected a numeric Electron application version")
    if source.name != "InvoicePlatformSpike-win32-x64" or not (source / "InvoicePlatformSpike.exe").is_file():
        raise ValueError("Expected the Electron Windows x64 output folder")
    offline = source / "resources" / "offline-gpu"
    if offline.is_dir() != (variant == "offline"):
        raise ValueError("GPU bundle does not match the distribution variant")
    if not (source / "resources" / "cpu-models").is_dir():
        raise ValueError("The Windows distribution requires the bundled CPU models")
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f"InvoicePlatformSpike-{version}-{variant}-windows-x64.zip"
    checksum = archive.with_suffix(".zip.sha256")
    if archive.exists() or checksum.exists():
        raise FileExistsError(archive)
    partial = archive.with_suffix(".zip.partial")
    with ZipFile(partial, "x", compression=ZIP_DEFLATED, compresslevel=level) as writer:
        for file in sorted(source.rglob("*")):
            entry = file.lstat()
            if entry.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Unexpected reparse point: {file.relative_to(source)}")
            if file.is_file():
                # The signed component parts are already fragments of a compressed archive.
                compression = ZIP_STORED if offline in file.parents and re.fullmatch(r"\.part\d{3}", file.suffix) else ZIP_DEFLATED
                writer.write(file, file.relative_to(source.parent).as_posix(), compress_type=compression)
    with ZipFile(partial) as reader:
        corrupt = reader.testzip()
        if corrupt is not None:
            raise ValueError(f"Archive CRC failed: {corrupt}")
    with partial.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    partial.rename(archive)
    checksum.write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return archive, digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("variant", choices=("standard", "offline"))
    parser.add_argument("version")
    parser.add_argument("destination", type=Path)
    parser.add_argument("--level", type=int, choices=range(10), default=6)
    args = parser.parse_args()
    started = time.perf_counter()
    archive, digest = create_archive(args.source.absolute(), args.variant, args.version, args.destination, args.level)
    print(f"{digest}  {archive}  {archive.stat().st_size} bytes  {time.perf_counter()-started:.2f} s (including verification)")

import hashlib
from io import BytesIO
from pathlib import Path
import stat
import zipfile

import pytest

from platform_app.gpu_component import extract
from platform_app.gpu_archive import OFFLINE_PREFIX, bundle_lease, reclaim_bundle, signed_parts


@pytest.mark.parametrize("name", ["../outside", "C:/outside", "python/../outside", "python/NUL.txt",
                                 "python/bin\\outside", "python/file:stream", "python/file."])
def test_component_paths_fail_closed(tmp_path, name):
    archive = tmp_path / "component.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        info = zipfile.ZipInfo('fixture')
        info.filename = name  # Keep raw Windows separators when building the hostile ZIP.
        bundle.writestr(info, b'test')
    with pytest.raises(ValueError, match="GPU_ARCHIVE_PATH"):
        extract(archive, tmp_path / "stage", 4)


def test_component_rejects_links_and_unexpected_size(tmp_path):
    archive = tmp_path / "component.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        bundle.writestr(info, "target")
    with pytest.raises(ValueError, match="GPU_ARCHIVE_SIZE"):
        extract(archive, tmp_path / "stage", 1)
    with pytest.raises(ValueError, match="GPU_ARCHIVE_PATH"):
        extract(archive, tmp_path / "stage", 6)


def test_component_extraction_retains_exact_bytes(tmp_path):
    archive = tmp_path / "component.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("python/test.txt", "hello")
    extract(archive, tmp_path / "stage", 5)
    assert (tmp_path / "stage/python/test.txt").read_bytes() == b"hello"


def component_parts(tmp_path):
    inner = BytesIO()
    with zipfile.ZipFile(inner, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("python/bin.txt", bytes(range(256)) * 7)
        archive.writestr("app/models.txt", b"models remain untouched")
    payload = inner.getvalue()
    parts = [payload[:15], payload[15:119], payload[119:-10], payload[-10:]]
    entries = [{"name": f"gpu-test.part{index:03}", "bytes": len(part),
                "sha256": hashlib.sha256(part).hexdigest()} for index, part in enumerate(parts)]
    return parts, {"parts": entries, "archiveBytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest(),
                   "installedBytes": 256 * 7 + len(b"models remain untouched")}


@pytest.mark.parametrize("external", [False, True])
def test_streams_zip_across_file_and_footer_boundaries(tmp_path, external):
    parts, recipe = component_parts(tmp_path)
    source = tmp_path / "offline.zip" if external else tmp_path
    if external:
        with zipfile.ZipFile(source, "w") as archive:
            for entry, part in zip(recipe["parts"], parts):
                archive.writestr(OFFLINE_PREFIX + entry["name"], part)
    else:
        for entry, part in zip(recipe["parts"], parts):
            (source / entry["name"]).write_bytes(part)
    output = tmp_path / "stage"
    with signed_parts(source, recipe) as file:
        extract(file, output, recipe["installedBytes"])
    assert (output / "python/bin.txt").read_bytes() == bytes(range(256)) * 7
    assert not (output / "archive.zip").exists()
    recipe["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="GPU_DIGEST"):
        with signed_parts(source, recipe):
            pytest.fail("corrupt archive passed verification")


def test_reclaims_only_installed_copies_and_keeps_repair_media(tmp_path):
    parts, recipe = component_parts(tmp_path)
    program = tmp_path / "InvoicePlatformWorkbench"
    folder = program / "resources" / "offline-gpu"
    folder.mkdir(parents=True)
    archive = tmp_path / "offline.zip"
    with zipfile.ZipFile(archive, "w") as outer:
        for entry, payload in zip(recipe["parts"], parts):
            outer.writestr(OFFLINE_PREFIX + entry["name"], payload)
            (folder / entry["name"]).write_bytes(payload)
    assert len(list(folder.iterdir())) == len(parts)
    with pytest.raises(ValueError, match="GPU_SOURCE"):
        reclaim_bundle(folder, recipe)
    (program / ".invoice-electron-install").write_text(program.name, encoding="utf-8")
    receipt = folder / "installed-source.txt"
    receipt.write_text(f"{archive}\n{'0' * 64}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="GPU_DIGEST"):
        reclaim_bundle(folder, recipe)
    assert all((folder / p["name"]).is_file() for p in recipe["parts"])
    receipt.write_text(f"{archive}\n{hashlib.sha256(archive.read_bytes()).hexdigest()}\n", encoding="utf-8")
    if __import__("os").name == "nt":
        with bundle_lease(folder), pytest.raises(OSError):
            reclaim_bundle(folder, recipe)
    assert reclaim_bundle(folder, recipe) == recipe["archiveBytes"]
    assert archive.is_file()
    assert receipt.is_file()
    assert reclaim_bundle(folder, recipe) == 0
    with signed_parts(archive, recipe) as repaired:
        extract(repaired, tmp_path / "repaired", recipe["installedBytes"])
    assert (tmp_path / "repaired/app/models.txt").is_file()

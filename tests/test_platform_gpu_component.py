from pathlib import Path
import stat
import zipfile

import pytest

from platform_app.gpu_component import extract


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

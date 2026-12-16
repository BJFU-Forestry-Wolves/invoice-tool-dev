"""Desktop GPU hardware probe and bounded component extraction."""
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
from uuid import UUID
import zipfile


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def guid(value):
    return (C.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)


def method(pointer, index, result, *arguments):
    table = C.cast(pointer, C.POINTER(C.POINTER(C.c_void_p))).contents
    return C.WINFUNCTYPE(result, C.c_void_p, *arguments)(table[index])


def dxgi():
    class Adapter(C.Structure):
        _fields_ = [("name", W.WCHAR * 128), ("vendor", W.UINT), ("device", W.UINT),
                    ("subsystem", W.UINT), ("revision", W.UINT), ("dedicated", C.c_size_t),
                    ("system", C.c_size_t), ("shared", C.c_size_t), ("luid", W.DWORD * 2), ("flags", W.UINT)]

    factory = C.c_void_p()
    create = C.WinDLL("dxgi.dll", winmode=0x800).CreateDXGIFactory1
    if create(C.byref(guid("770aae78-f26f-4dba-a829-253c83d1b387")), C.byref(factory)) < 0:
        return []
    result = []
    try:
        for index in range(32):
            adapter = C.c_void_p()
            if method(factory, 12, C.c_long, W.UINT, C.POINTER(C.c_void_p))(factory, index, C.byref(adapter)) < 0:
                break
            try:
                info = Adapter()
                if method(adapter, 10, C.c_long, C.POINTER(Adapter))(adapter, C.byref(info)) >= 0 and not info.flags & 2:
                    result.append(dict(name=info.name, vendor=info.vendor, memory=info.dedicated))
            finally:
                method(adapter, 2, W.ULONG)(adapter)
    finally:
        method(factory, 2, W.ULONG)(factory)
    return result


def cuda_devices():
    cuda = C.WinDLL("nvcuda.dll", winmode=0x800)
    if cuda.cuInit(0):
        return 0, []
    version, count = C.c_int(), C.c_int()
    if cuda.cuDriverGetVersion(C.byref(version)) or cuda.cuDeviceGetCount(C.byref(count)):
        return 0, []
    uuid_call = getattr(cuda, "cuDeviceGetUuid_v2", None) or cuda.cuDeviceGetUuid
    devices = []
    for index in range(min(count.value, 32)):
        device, major, minor = C.c_int(), C.c_int(), C.c_int()
        memory = C.c_size_t()
        identifier = (C.c_ubyte * 16)()
        name = C.create_string_buffer(128)
        if (cuda.cuDeviceGet(C.byref(device), index) or uuid_call(C.byref(identifier), device)
                or cuda.cuDeviceGetName(name, len(name), device)
                or cuda.cuDeviceGetAttribute(C.byref(major), 75, device)
                or cuda.cuDeviceGetAttribute(C.byref(minor), 76, device)
                or cuda.cuDeviceTotalMem_v2(C.byref(memory), device)):
            continue
        devices.append(dict(uuid="GPU-" + str(UUID(bytes=bytes(identifier))), name=name.value.decode("utf8", "replace"),
                            memory=memory.value, free=None, capability=major.value * 10 + minor.value))
    return version.value, devices


def telemetry(devices):
    class Memory(C.Structure):
        _fields_ = [(key, C.c_ulonglong) for key in ("total", "free", "used")]

    locations = [Path(os.environ["SystemRoot"]) / "System32", Path(os.environ["ProgramFiles"]) / "NVIDIA Corporation/NVSMI"]
    for location in locations:
        try:
            lib = C.WinDLL(str(location / "nvml.dll"), winmode=0x900)
            if lib.nvmlInit_v2():
                continue
            try:
                version = C.create_string_buffer(80)
                lib.nvmlSystemGetDriverVersion(version, len(version))
                for device in devices:
                    handle, info, utilization = C.c_void_p(), Memory(), (C.c_uint * 2)()
                    if not lib.nvmlDeviceGetHandleByUUID(device["uuid"].encode("ascii"), C.byref(handle)):
                        if not lib.nvmlDeviceGetMemoryInfo(handle, C.byref(info)):
                            device["free"] = info.free
                        if not lib.nvmlDeviceGetUtilizationRates(handle, C.byref(utilization)):
                            device["utilization"] = utilization[0]
                return version.value.decode("ascii", "replace")
            finally:
                lib.nvmlShutdown()
        except (OSError, AttributeError):
            continue
    for location in locations:
        executable = location / "nvidia-smi.exe"
        if not executable.is_file():
            continue
        try:
            output = subprocess.check_output([str(executable), "--query-gpu=uuid,driver_version,memory.free",
                                              "--format=csv,noheader,nounits"], text=True, timeout=5,
                                             creationflags=subprocess.CREATE_NO_WINDOW)
            driver = ""
            for row in output.splitlines():
                uuid, driver, memory = (value.strip() for value in row.split(","))
                for device in devices:
                    if uuid.lower() == device["uuid"].lower() and memory.isdecimal():
                        device["free"] = int(memory) * 1024**2
            return driver
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return ""


def network_cost():
    ole = C.WinDLL("ole32.dll", winmode=0x800)
    if ole.CoInitializeEx(None, 0) < 0:
        return "unknown"
    interface = C.c_void_p()
    try:
        clsid = guid("dcb00c01-570f-4a9b-8d69-199fdbA5723b")
        iid = guid("dcb00008-570f-4a9b-8d69-199fdbA5723b")
        if ole.CoCreateInstance(C.byref(clsid), None, 1, C.byref(iid), C.byref(interface)) < 0:
            return "unknown"
        cost = W.DWORD()
        if method(interface, 3, C.c_long, C.POINTER(W.DWORD), C.c_void_p)(interface, C.byref(cost), None) < 0:
            return "unknown"
        return "unmetered" if cost.value == 1 else "metered" if cost.value else "unknown"
    finally:
        if interface:
            method(interface, 2, W.ULONG)(interface)
        ole.CoUninitialize()


def probe():
    if sys.platform != "win32":
        return dict(adapters=[], devices=[], driver="", cuda=0, network="unknown")
    try:
        adapters = dxgi()
    except OSError:
        adapters = []
    try:
        version, devices = cuda_devices()
    except (OSError, AttributeError):
        version, devices = 0, []
    return dict(adapters=adapters, devices=devices, cuda=version,
                driver=telemetry(devices) if devices else "", network=network_cost())


def extract(archive, destination, byte_limit):
    """Extract a signed archive into a fresh, private staging directory."""
    reserved = re.compile(r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.I)
    with zipfile.ZipFile(archive) as bundle:
        members = bundle.infolist()
        if not members or len(members) > 150000 or sum(member.file_size for member in members) != byte_limit:
            raise ValueError("GPU_ARCHIVE_SIZE")
        seen = set()
        for item in members:
            name = item.orig_filename
            parts = name.removesuffix("/").split("/")
            mode = stat.S_IFMT(item.external_attr >> 16)
            canonical = "/".join(parts).casefold()
            if (not parts or name.startswith("/") or "\\" in name
                    or any(not part or part in (".", "..") or part[-1] in ". " or reserved.match(part)
                           or re.search(r'[<>:"|?*\x00-\x1f]', part) for part in parts)
                    or canonical in seen or mode not in (0, stat.S_IFREG, stat.S_IFDIR)):
                raise ValueError("GPU_ARCHIVE_PATH")
            seen.add(canonical)
            target = destination.joinpath(*PurePosixPath(name).parts)
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            remaining = item.file_size
            with bundle.open(item) as source, target.open("xb") as output:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("GPU_ARCHIVE_SIZE")
                    output.write(chunk)
            if remaining:
                raise ValueError("GPU_ARCHIVE_SIZE")


def command(argv):
    try:
        action, *args = argv
        if action == "probe" and not args:
            result = probe()
        elif action == "extract" and len(args) == 3:
            extract(Path(args[0]), Path(args[1]), int(args[2]))
            result = {"ok": True}
        elif action in ("extract-parts", "verify-parts", "reclaim-offline") and len(args) == (3 if action == "extract-parts" else 2):
            from .gpu_archive import MAX_RECIPE, reclaim_bundle, signed_parts
            source, recipe_path = map(Path, args[:2])
            with recipe_path.open("rb") as config:
                data = config.read(MAX_RECIPE + 1)
            if len(data) > MAX_RECIPE:
                raise ValueError("GPU_MANIFEST")
            recipe = json.loads(data)
            if action == "reclaim-offline":
                result = {"freed": reclaim_bundle(source, recipe)}
            else:
                with signed_parts(source, recipe) as stream:
                    if action == "extract-parts":
                        extract(stream, Path(args[2]), recipe["installedBytes"])
                result = {"ok": True}
        elif action == "offline-manifest" and len(args) == 1:
            from .gpu_archive import MAX_RECIPE, OFFLINE_PREFIX
            with zipfile.ZipFile(args[0]) as archive, archive.open(OFFLINE_PREFIX + "gpu-manifest.json") as stream:
                raw = stream.read(MAX_RECIPE + 1)
            if len(raw) > MAX_RECIPE:
                raise ValueError("GPU_MANIFEST")
            result = {"envelope": raw.decode("utf-8")}
        elif action == "models" and len(args) == 2:
            from order_date.model_manager import inspect_models
            result = {"ok": inspect_models(Path(args[0]), Path(args[1])).ready}
        elif action == 'benchmark' and len(args) == 2:
            from order_date.gpu_worker import self_test
            result = self_test(models=args[0], manifest=args[1], device='cpu', benchmark=True)
        else:
            raise ValueError("GPU_HELPER_COMMAND")
        print(json.dumps(result, ensure_ascii=True), flush=True)
        return 0
    except Exception:
        print('{"error":"GPU_HELPER_FAILED"}', flush=True)
        return 1

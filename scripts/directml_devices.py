"""DXGI adapter order matches DirectML device_id. Software adapters are excluded."""
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass
import sys
from uuid import UUID


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    index: int | None
    vendor: int | None
    dedicated_bytes: int
    directx12: bool
    pci: str | None = None


CPU = Device("cpu", "CPU", None, None, 0, False)


def _iid(value):
    return (c.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)


def _call(obj, index, result, *types):
    return c.WINFUNCTYPE(result, c.c_void_p, *types)(
        c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents[index])


def _pci_address(luid):
    """Resolve DXGI logical views to a PCI bus/device/function when available."""
    class Open(c.Structure):
        _fields_ = [("luid", w.DWORD * 2), ("handle", w.UINT)]

    class Query(c.Structure):
        _fields_ = [("handle", w.UINT), ("kind", w.UINT), ("data", c.c_void_p), ("size", w.UINT)]

    try:
        gdi = c.WinDLL("gdi32.dll", winmode=0x800)
        open_adapter = gdi.D3DKMTOpenAdapterFromLuid
        query = gdi.D3DKMTQueryAdapterInfo
        close = gdi.D3DKMTCloseAdapter
    except (OSError, AttributeError):
        return None
    adapter = Open(luid)
    if open_adapter(c.byref(adapter)) != 0:
        return None
    try:
        address = (w.UINT * 3)()
        # D3DKMT_ADAPTERADDRESS, KMTQAITYPE_ADAPTERADDRESS
        request = Query(adapter.handle, 6, c.addressof(address), c.sizeof(address))
        if query(c.byref(request)) != 0:
            return None
        bus, slot, function = address
        if not any(address) or bus > 255 or slot > 31 or function > 7:
            return None
        return f"{bus:02x}:{slot:02x}.{function}"
    finally:
        close(c.byref(w.UINT(adapter.handle)))


def automatic_devices(devices):
    hardware = sorted((d for d in devices if d.index is not None and d.directx12),
                      key=lambda d: (-d.dedicated_bytes, d.index))
    physical = {}
    for item in hardware:
        if item.pci:
            physical.setdefault(item.pci, item)
    def model(item):
        return item.vendor, item.name.strip().casefold(), item.dedicated_bytes
    known = {model(d) for d in physical.values()}
    return [*physical.values(), *(d for d in hardware if not d.pci and model(d) not in known)]


def enumerate_devices():
    if sys.platform != "win32":
        return [CPU]

    class Desc(c.Structure):
        _fields_ = [("name", w.WCHAR * 128), ("vendor", w.UINT), ("device", w.UINT),
                    ("subsystem", w.UINT), ("revision", w.UINT), ("dedicated", c.c_size_t),
                    ("system", c.c_size_t), ("shared", c.c_size_t), ("luid", w.DWORD * 2),
                    ("flags", w.UINT)]

    try:
        create = c.WinDLL("dxgi.dll", winmode=0x800).CreateDXGIFactory1
        d3d = c.WinDLL("d3d12.dll", winmode=0x800).D3D12CreateDevice
    except (OSError, AttributeError):
        return [CPU]

    factory = c.c_void_p()
    create.argtypes = [c.c_void_p, c.POINTER(c.c_void_p)]
    create.restype = c.c_long
    if create(c.byref(_iid("770aae78-f26f-4dba-a829-253c83d1b387")), c.byref(factory)) < 0:
        return [CPU]
    d3d.argtypes = [c.c_void_p, w.UINT, c.c_void_p, c.c_void_p]
    d3d.restype = c.c_long
    devices = []
    try:
        for index in range(32):
            adapter = c.c_void_p()
            if _call(factory, 12, c.c_long, w.UINT, c.POINTER(c.c_void_p))(factory, index, c.byref(adapter)) < 0:
                break
            try:
                desc = Desc()
                if _call(adapter, 10, c.c_long, c.POINTER(Desc))(adapter, c.byref(desc)) < 0 or desc.flags & 2:
                    continue
                support = d3d(adapter, 0xb000, c.byref(_iid("189819f1-1db6-4b57-be54-1821339b85f7")), None) >= 0
                stable = f"dxgi:{desc.luid[1]:08x}{desc.luid[0]:08x}"
                devices.append(Device(stable, desc.name, index, desc.vendor, desc.dedicated, support, _pci_address(desc.luid)))
            finally:
                _call(adapter, 2, w.ULONG)(adapter)
    finally:
        _call(factory, 2, w.ULONG)(factory)
    return [*devices, CPU]

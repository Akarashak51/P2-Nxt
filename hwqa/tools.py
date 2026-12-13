"""The tool registry: the complete set of things the assistant can do.

Every tool is zero-argument and read-only. A model can only choose a name from
this registry. Results are cached with a per-tool TTL, so follow-up questions are
O(1) while volatile readings (battery, temperature) stay fresh.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

from hwqa import parsers, units
from hwqa.host import Host
from hwqa.parsers import clean, to_float, to_int

STATIC, SLOW, LIVE = 3600.0, 30.0, 2.0  # cache lifetimes in seconds

_PCI_VENDORS = {"0x8086": "Intel", "0x10de": "NVIDIA", "0x1002": "AMD", "0x1022": "AMD"}


@dataclass
class ToolResult:
    tool: str
    ok: bool
    data: dict = field(default_factory=dict)
    source: str = ""
    note: str = ""
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    ttl: float
    run: Callable[[Host], ToolResult]


_REGISTRY: dict[str, Tool] = {}


def tool(name: str, ttl: float, description: str):
    """Register a tool. Adding a capability means adding one decorated function."""
    def register(function: Callable[[Host], tuple]):
        def run(host: Host) -> ToolResult:
            data, source, note = function(host)
            return ToolResult(name, bool(data), data or {}, source, note)
        _REGISTRY[name] = Tool(name, description, ttl, run)
        return function
    return register


def _failure(reason: str, what: str) -> str:
    return {
        "not_installed": f"{what} is not installed",
        "permission_denied": f"{what} needs root access",
        "timeout": f"{what} timed out",
    }.get(reason, f"{what} failed")


@tool("get_system_info", SLOW, "Laptop vendor and model, motherboard, BIOS, Linux distribution, kernel and uptime.")
def system_info(host: Host):
    dmi = lambda key: clean(host.read(f"/sys/class/dmi/id/{key}"))
    os_release = parsers.parse_key_values(host.read("/etc/os-release") or "", "=")
    uptime = to_float((host.read("/proc/uptime") or "").split(" ")[0])
    data = {
        "vendor": dmi("sys_vendor"),
        "model": dmi("product_name"),
        "board": dmi("board_name"),
        "bios_version": dmi("bios_version"),
        "bios_date": dmi("bios_date"),
        "os": clean(os_release.get("PRETTY_NAME")),
        "kernel": clean(host.read("/proc/sys/kernel/osrelease")),
        "uptime": f"{int(uptime // 3600)} h {int(uptime % 3600 // 60)} min" if uptime else None,
    }
    return (data if any(data.values()) else {}), "/sys/class/dmi/id, /etc/os-release, /proc", ""


@tool("get_cpu_info", STATIC, "CPU model, architecture, physical cores, threads, maximum clock and virtualisation support.")
def cpu_info(host: Host):
    result = host.run("lscpu")
    if result.ok:
        f = parsers.parse_lscpu(result.stdout)
        sockets = to_int(f.get("Socket(s)")) or to_int(f.get("Cluster(s)")) or 1
        per_socket = to_int(f.get("Core(s) per socket")) or to_int(f.get("Core(s) per cluster"))
        max_mhz = to_float(f.get("CPU max MHz"))
        return {
            "model": clean(f.get("Model name")),
            "architecture": clean(f.get("Architecture")),
            "cores": sockets * per_socket if per_socket else None,
            "threads": to_int(f.get("CPU(s)")),
            "max_clock": f"{max_mhz / 1000:.2f} GHz" if max_mhz else None,
            "virtualization": clean(f.get("Virtualization")),
            "l3_cache": clean(f.get("L3 cache")),
        }, "lscpu -J", ""

    text = host.read("/proc/cpuinfo")
    if not text:
        return {}, "", _failure(result.reason, "lscpu")
    blocks = [parsers.parse_key_values(b) for b in text.split("\n\n") if b.strip()]
    cores = {(b.get("physical id"), b.get("core id")) for b in blocks if "core id" in b}
    return {
        "model": clean(blocks[0].get("model name")),
        "architecture": None,
        "cores": len(cores) or None,
        "threads": sum(1 for b in blocks if "processor" in b),
        "max_clock": None,
        "virtualization": None,
        "l3_cache": clean(blocks[0].get("cache size")),
    }, "/proc/cpuinfo", _failure(result.reason, "lscpu")


@tool("get_memory_usage", LIVE, "Usable, used and available RAM and swap right now. No root needed.")
def memory_usage(host: Host):
    raw = parsers.parse_key_values(host.read("/proc/meminfo") or "")
    kib = {k: to_int(v.split()[0]) for k, v in raw.items() if v}
    total, available = kib.get("MemTotal"), kib.get("MemAvailable")
    if not total:
        return {}, "", "/proc/meminfo is unreadable"
    swap = kib.get("SwapTotal") or 0
    return {
        "usable": units.ram(total * 1024),
        "available": units.ram(available * 1024) if available is not None else None,
        "used": units.ram((total - available) * 1024) if available is not None else None,
        "used_percent": round(100 * (total - available) / total) if available is not None else None,
        "swap_total": units.ram(swap * 1024) if swap else None,
    }, "/proc/meminfo", ""


@tool("get_memory_slots", STATIC, "RAM modules, slot count, free slots, memory type and speed, and the board's maximum capacity. Needs root (dmidecode).")
def memory_slots(host: Host):
    result = host.run("dmidecode_memory")
    if not result.ok:
        return {}, "", _failure(result.reason, "dmidecode")
    parsed = parsers.parse_dmidecode_memory(result.stdout)
    if parsed is None:
        return {}, "", "the firmware exposes no memory tables (common in virtual machines)"

    slots = parsed["slots"]
    filled = [s for s in slots if s["size_bytes"]]
    installed = sum(s["size_bytes"] for s in filled)
    total_slots, maximum = parsed["total_slots"], parsed["max_capacity_bytes"]
    free_slots = max(total_slots - len(filled), 0) if slots else None
    headroom = max(maximum - installed, 0) if maximum and installed else None
    per_slot = maximum // total_slots if maximum and total_slots else None
    return {
        "installed": units.ram(installed) if installed else None,
        "maximum": units.ram(maximum) if maximum else None,
        "headroom": units.ram(headroom) if headroom is not None else None,
        "per_slot_estimate": units.ram(per_slot) if per_slot else None,
        "addable_without_removing": units.ram(min(headroom, free_slots * per_slot))
            if headroom and free_slots and per_slot else None,
        "total_slots": total_slots,
        "used_slots": len(filled) if slots else None,
        "free_slots": free_slots,
        "soldered_modules": sum(s["soldered"] for s in filled),
        "modules": [
            {**{k: v for k, v in s.items() if k != "size_bytes"},
             "size": units.ram(s["size_bytes"]) if s["size_bytes"] else None}
            for s in slots
        ],
    }, "dmidecode -t memory", ""


def _storage_kind(device: dict) -> str:
    name, transport = device["name"], device["transport"]
    if name.startswith("nvme") or transport == "nvme":
        return "NVMe SSD"
    if transport == "virtio" or name.startswith(("vd", "xvd")):
        return "virtual disk"  # the rotational flag is meaningless here
    if name.startswith("mmcblk"):
        return "eMMC / SD card"
    kind = "HDD" if device["rotational"] else "SSD"
    if transport == "usb":
        return f"USB {kind}" if device["rotational"] else "USB flash drive or SSD"
    return f"SATA {kind}" if transport == "sata" else kind


def _sysfs_block_devices(host: Host) -> list[dict]:
    devices = []
    for path in host.glob("/sys/block/*"):
        name = path.rsplit("/", 1)[-1]
        devices.append({
            "name": name,
            "type": "disk",
            "size": (to_int(host.read(f"{path}/size")) or 0) * 512,  # always 512-byte units
            "model": clean(host.read(f"{path}/device/model")),
            "rotational": host.read(f"{path}/queue/rotational") == "1",
            "transport": "nvme" if name.startswith("nvme") else None,
            "removable": host.read(f"{path}/removable") == "1",
        })
    return devices


@tool("get_storage_devices", SLOW, "Physical drives with size, model and type (NVMe SSD, SATA SSD, HDD, USB).")
def storage_devices(host: Host):
    result = host.run("lsblk")
    devices = parsers.parse_lsblk(result.stdout) if result.ok else _sysfs_block_devices(host)
    note = "" if result.ok else _failure(result.reason, "lsblk")
    drives = [
        {
            "name": d["name"],
            "model": d["model"],
            "size": units.disk(d["size"]),
            "kind": _storage_kind(d),
            "removable": d["removable"],
        }
        for d in devices
        if d["type"] == "disk" and d["size"] > 0 and not d["name"].startswith(("loop", "ram", "zram"))
    ]
    return ({"drives": drives} if drives else {}), "lsblk -J" if result.ok else "/sys/block", note


@tool("get_disk_usage", LIVE, "Used and free space on mounted filesystems.")
def disk_usage(host: Host):
    seen: set[str] = set()
    volumes = []
    for line in (host.read("/proc/mounts") or "").splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        device, mountpoint, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
        if fstype in ("squashfs", "erofs", "iso9660"):
            continue  # read-only images are always "100% full"
        # Real block devices only; bind mounts and subvolumes are de-duplicated.
        if not device.startswith("/dev/") or device.startswith("/dev/loop") or device in seen:
            continue
        usage = host.disk_usage(mountpoint)
        if usage is None or not usage[0]:
            continue
        seen.add(device)
        total, used, free = usage
        volumes.append({
            "mountpoint": clean(mountpoint),
            "filesystem": clean(fstype),
            "total": units.disk(total),
            "used": units.disk(used),
            "free": units.disk(free),
            "used_percent": round(100 * used / (used + free)) if used + free else 0,
        })
    return ({"volumes": volumes} if volumes else {}), "/proc/mounts, statvfs", ""


def _pci_from_sysfs(host: Host, class_prefix: str) -> list[dict]:
    devices = []
    for path in host.glob("/sys/bus/pci/devices/*"):
        if (host.read(f"{path}/class") or "").startswith(class_prefix):
            vendor = host.read(f"{path}/vendor") or ""
            devices.append({
                "vendor": _PCI_VENDORS.get(vendor, vendor or None),
                "name": f"device id {host.read(f'{path}/device')}",
                "driver": host.link_name(f"{path}/driver"),
            })
    return devices


@tool("get_gpu_info", STATIC, "Graphics adapters: vendor, model, kernel driver and, where the driver reports it, VRAM.")
def gpu_info(host: Host):
    result = host.run("lspci")
    sources = []
    if result.ok:
        sources.append("lspci -vmm -k")
        gpus = [
            {"vendor": clean(r.get("Vendor")), "name": clean(r.get("Device")), "driver": clean(r.get("Driver"))}
            for r in parsers.parse_lspci(result.stdout)
            if any(k in r["Class"] for k in ("VGA", "3D controller", "Display controller"))
        ]
        note = ""
    else:
        sources.append("/sys/bus/pci")
        gpus = _pci_from_sysfs(host, "0x03")
        note = _failure(result.reason, "lspci")

    smi = host.run("nvidia_smi")
    extra = parsers.parse_nvidia_smi(smi.stdout) if smi.ok else []
    nvidia = [g for g in gpus if "nvidia" in (g["vendor"] or "").lower()]
    for gpu, details in zip(nvidia, extra):
        gpu["name"] = details["name"] or gpu["name"]
        gpu["vram"] = units.ram(details["vram_bytes"]) if details["vram_bytes"] else None
        gpu["driver_version"] = details["driver_version"]
    if extra:
        sources.append("nvidia-smi")

    amd_vram = iter(
        value for value in
        (to_int(host.read(p)) for p in host.glob("/sys/class/drm/card*/device/mem_info_vram_total"))
        if value
    )
    for gpu in gpus:
        if any(v in (gpu["vendor"] or "") for v in ("AMD", "ATI")):
            vram = next(amd_vram, None)
            gpu["vram"] = units.ram(vram) if vram else None
    if not gpus:
        note = note or "no graphics adapter is listed (normal in a virtual machine)"
    return ({"gpus": gpus} if gpus else {}), ", ".join(sources), note


@tool("get_network_adapters", SLOW, "Physical Wi-Fi and Ethernet adapters with link state and driver. No MAC or IP addresses.")
def network_adapters(host: Host):
    adapters = []
    for path in host.glob("/sys/class/net/*"):
        if not host.exists(f"{path}/device"):
            continue  # loopback, bridges, VPN tunnels
        speed = to_int(host.read(f"{path}/speed"))
        adapters.append({
            "interface": clean(path.rsplit("/", 1)[-1]),
            "kind": "Wi-Fi" if host.exists(f"{path}/wireless") or host.exists(f"{path}/phy80211") else "Ethernet",
            "state": clean(host.read(f"{path}/operstate")),
            "driver": host.link_name(f"{path}/device/driver"),
            "link_speed": f"{speed} Mb/s" if speed and speed > 0 else None,
        })
    return ({"adapters": adapters} if adapters else {}), "/sys/class/net", ""


@tool("get_battery_info", LIVE, "Battery charge, status, health (full vs design capacity) and cycle count.")
def battery_info(host: Host):
    batteries = []
    for path in host.glob("/sys/class/power_supply/*"):
        if host.read(f"{path}/type") != "Battery" or host.read(f"{path}/scope") == "Device":
            continue  # "Device" scope = mouse or headset battery
        value = lambda key: to_int(host.read(f"{path}/{key}"))
        full = value("energy_full") or value("charge_full")
        design = value("energy_full_design") or value("charge_full_design")
        cycles = value("cycle_count")
        batteries.append({
            "name": clean(path.rsplit("/", 1)[-1]),
            "charge_percent": value("capacity"),
            "status": clean(host.read(f"{path}/status")),
            "health_percent": round(100 * full / design) if full and design else None,
            "cycle_count": cycles if cycles else None,
        })
    note = "" if batteries else "no battery is exposed by this machine"
    return ({"batteries": batteries} if batteries else {}), "/sys/class/power_supply", note


@tool("get_thermal_info", LIVE, "Current temperatures and fan speeds from hardware sensors.")
def thermal_info(host: Host):
    sensors, fans = [], []
    for chip in host.glob("/sys/class/hwmon/hwmon*"):
        chip_name = clean(host.read(f"{chip}/name")) or "sensor"
        for path in host.glob(f"{chip}/temp*_input"):
            milli = to_int(host.read(path))
            if milli is None or not 0 < milli < 150_000:
                continue  # disconnected sensors report nonsense
            label = clean(host.read(path.replace("_input", "_label")))
            sensors.append({"sensor": f"{chip_name} {label}" if label else chip_name, "celsius": round(milli / 1000)})
        for path in host.glob(f"{chip}/fan*_input"):
            rpm = to_int(host.read(path))
            if rpm is not None:
                fans.append({"fan": chip_name, "rpm": rpm})
    data = {"temperatures": sensors, "fans": fans} if sensors or fans else {}
    return data, "/sys/class/hwmon", "" if data else "no hardware sensors are exposed"


@tool("get_display_info", SLOW, "Connected screens and their preferred resolution.")
def display_info(host: Host):
    screens = []
    for path in host.glob("/sys/class/drm/card*-*"):
        if host.read(f"{path}/status") != "connected":
            continue
        connector = path.rsplit("/", 1)[-1].partition("-")[2]
        modes = (host.read(f"{path}/modes") or "").splitlines()
        screens.append({
            "connector": clean(connector),
            "built_in": connector.startswith(("eDP", "LVDS", "DSI")),
            "resolution": clean(modes[0]) if modes else None,
        })
    return ({"screens": screens} if screens else {}), "/sys/class/drm", "" if screens else "no connected display is reported"


@tool("get_audio_info", STATIC, "Sound cards.")
def audio_info(host: Host):
    cards = []
    for line in (host.read("/proc/asound/cards") or "").splitlines():
        head, found, rest = line.partition("]:")
        if found:
            cards.append(clean(rest.partition(" - ")[2] or rest))
    return ({"cards": cards} if cards else {}), "/proc/asound/cards", ""


@tool("get_usb_devices", SLOW, "USB devices currently connected, including webcams and Bluetooth radios on the USB bus.")
def usb_devices(host: Host):
    devices = []
    for path in host.glob("/sys/bus/usb/devices/*"):
        product = clean(host.read(f"{path}/product"))
        if product and host.read(f"{path}/bDeviceClass") != "09":  # skip hubs
            devices.append({"product": product, "manufacturer": clean(host.read(f"{path}/manufacturer"))})
    return ({"devices": devices} if devices else {}), "/sys/bus/usb", ""


class Toolbox:
    """Thread-safe, cached access to the registry for one host."""

    def __init__(self, host: Host, clock: Callable[[], float] = time.monotonic):
        self.host = host
        self._clock = clock
        self._cache: dict[str, tuple[float, ToolResult]] = {}
        self._locks = {name: threading.Lock() for name in _REGISTRY}
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="hwqa-tool")

    @staticmethod
    def names() -> list[str]:
        return list(_REGISTRY)

    @staticmethod
    def schemas() -> list[dict]:
        """Function-calling schemas in the format Ollama and OpenAI accept."""
        return [
            {"type": "function", "function": {
                "name": t.name,
                "description": t.description,
                "parameters": {"type": "object", "properties": {}, "required": []},
            }}
            for t in _REGISTRY.values()
        ]

    def available_schemas(self) -> tuple[list[dict], list[str]]:
        """Schemas for tools usable on this machine, plus a note per tool left out."""
        schemas, missing = self.schemas(), []
        if self.host.find_binary("dmidecode_memory") is None:
            schemas = [s for s in schemas if s["function"]["name"] != "get_memory_slots"]
            missing.append("RAM slot and maximum capacity details are unavailable: dmidecode is not installed.")
        return schemas, missing

    def call(self, name: str) -> ToolResult:
        spec: Optional[Tool] = _REGISTRY.get(name)
        if spec is None:
            return ToolResult(str(name)[:60], False, note="rejected: not an allow-listed tool")
        with self._locks[name]:  # concurrent callers share one execution
            cached = self._cache.get(name)
            if cached:
                # Failures expire sooner, so fixing permissions or installing a tool takes effect.
                ttl = spec.ttl if cached[1].ok else min(spec.ttl, SLOW)
                if self._clock() - cached[0] < ttl:
                    return cached[1]
            started = time.perf_counter()
            try:
                result = spec.run(self.host)
            except Exception as error:  # one odd device must not crash the chat
                result = ToolResult(name, False, note=f"could not read this ({type(error).__name__})")
            result.elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            self._cache[name] = (self._clock(), result)
            return result

    def call_many(self, names: list[str]) -> dict[str, ToolResult]:
        """Run independent tools in parallel: latency is the slowest, not the sum."""
        unique = list(dict.fromkeys(names))
        return dict(zip(unique, self._pool.map(self.call, unique)))

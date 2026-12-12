"""A fictional laptop, for trying the app anywhere and for tests.

DemoHost replaces only the operating-system boundary, so the real parsers, tools,
router and answers all run exactly as they do on hardware.
"""

from __future__ import annotations

import fnmatch
import json

from hwqa.host import COMMANDS, CommandResult, Host

DMIDECODE = """# dmidecode 3.5
Handle 0x0040, DMI type 16, 23 bytes
Physical Memory Array
\tLocation: System Board Or Motherboard
\tUse: System Memory
\tMaximum Capacity: 64 GB
\tNumber Of Devices: 2

Handle 0x0041, DMI type 17, 92 bytes
Memory Device
\tSize: 16 GB
\tForm Factor: SODIMM
\tLocator: DIMM A
\tType: DDR5
\tSpeed: 5600 MT/s
\tConfigured Memory Speed: 5200 MT/s
\tManufacturer: ExampleMem
\tVolatile Size: 16 GB
\tCache Size: None
\tLogical Size: None

Handle 0x0042, DMI type 17, 92 bytes
Memory Device
\tSize: No Module Installed
\tForm Factor: SODIMM
\tLocator: DIMM B
\tType: Unknown
"""

LSPCI = """Slot:\t00:02.0
Class:\tVGA compatible controller
Vendor:\tIntel Corporation
Device:\tRaptor Lake-P [Iris Xe Graphics]
Driver:\ti915

Slot:\t01:00.0
Class:\t3D controller
Vendor:\tNVIDIA Corporation
Device:\tAD107M [GeForce RTX 4050 Mobile]
Driver:\tnvidia
"""


def _lscpu() -> str:
    rows = {
        "Architecture": "x86_64", "CPU(s)": "16", "Model name": "13th Gen Intel(R) Core(TM) i7-13620H",
        "Core(s) per socket": "10", "Socket(s)": "1", "CPU max MHz": "4900.0000",
        "Virtualization": "VT-x", "L3 cache": "24 MiB",
    }
    return json.dumps({"lscpu": [{"field": f"{k}:", "data": v} for k, v in rows.items()]})


OUTPUTS = {
    "lscpu": _lscpu(),
    "lsblk": json.dumps({"blockdevices": [
        {"name": "nvme0n1", "type": "disk", "size": 512110190592, "model": "Example NVMe 512GB",
         "rota": False, "tran": "nvme", "rm": False},
    ]}),
    "lspci": LSPCI,
    "nvidia_smi": "NVIDIA GeForce RTX 4050 Laptop GPU, 6141, 560.35.03\n",
    "dmidecode_memory": DMIDECODE,
}

_NET = "/sys/class/net"
_BAT = "/sys/class/power_supply/BAT0"
FILES = {
    "/sys/class/dmi/id/sys_vendor": "ExampleBook",
    "/sys/class/dmi/id/product_name": "Pro 15 (demo)",
    "/sys/class/dmi/id/bios_version": "1.14",
    "/sys/class/dmi/id/bios_date": "03/11/2026",
    "/etc/os-release": 'PRETTY_NAME="Ubuntu 24.04 LTS"',
    "/proc/sys/kernel/osrelease": "6.8.0-45-generic",
    "/proc/uptime": "12345.6 9999.0",
    "/proc/meminfo": "MemTotal: 16106000 kB\nMemAvailable: 9800000 kB\nSwapTotal: 4194300 kB",
    "/proc/mounts": "/dev/nvme0n1p2 / ext4 rw 0 0\n/dev/nvme0n1p1 /boot/efi vfat rw 0 0",
    "/proc/asound/cards": " 0 [PCH            ]: HDA-Intel - HDA Intel PCH",
    f"{_NET}/wlp0s20f3/device": "", f"{_NET}/wlp0s20f3/wireless": "",
    f"{_NET}/wlp0s20f3/operstate": "up",
    f"{_BAT}/type": "Battery", f"{_BAT}/capacity": "76", f"{_BAT}/status": "Discharging",
    f"{_BAT}/energy_full": "52000000", f"{_BAT}/energy_full_design": "57000000",
    f"{_BAT}/cycle_count": "214",
    "/sys/class/hwmon/hwmon0/name": "coretemp",
    "/sys/class/hwmon/hwmon0/temp1_input": "54000",
    "/sys/class/hwmon/hwmon0/temp1_label": "Package id 0",
    "/sys/class/drm/card0-eDP-1/status": "connected",
    "/sys/class/drm/card0-eDP-1/modes": "1920x1080",
    "/sys/bus/usb/devices/1-5/product": "Integrated Camera",
    "/sys/bus/usb/devices/1-5/bDeviceClass": "ef",
}
USAGE = {"/": (502_000_000_000, 188_000_000_000, 288_000_000_000),
         "/boot/efi": (1_100_000_000, 40_000_000, 1_060_000_000)}


class DemoHost(Host):
    is_demo = True

    def __init__(self, files=None, outputs=None, usage=None):
        self.files = FILES if files is None else files
        self.outputs = OUTPUTS if outputs is None else outputs
        self.usage = USAGE if usage is None else usage

    def find_binary(self, command_id):
        return f"(demo) {COMMANDS[command_id].binary}" if command_id in self.outputs else None

    def run(self, command_id):
        output = self.outputs.get(command_id)
        if isinstance(output, CommandResult):
            return output
        return CommandResult(True, output) if output is not None else CommandResult(False, reason="not_installed")

    def read(self, path):
        value = self.files.get(path)
        return None if value is None else value.strip()

    def glob(self, pattern):
        depth = pattern.count("/")
        matches = {"/".join(p.split("/")[:depth + 1]) for p in self.files if p.count("/") >= depth}
        return sorted(m for m in matches if fnmatch.fnmatchcase(m, pattern))

    def exists(self, path):
        return path in self.files

    def link_name(self, path):
        return "iwlwifi" if path.endswith("wlp0s20f3/device/driver") else None

    def disk_usage(self, mountpoint):
        return self.usage.get(mountpoint)

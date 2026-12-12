"""Pure functions: raw command or file text in, structured data out.

Each parser is a single pass over its input, O(n). No I/O happens here, so every
function is testable with a captured string from any distro.
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Optional

from hwqa.units import parse_size

_PLACEHOLDERS = {
    "", "unknown", "not specified", "not provided", "none", "no dimm",
    "to be filled by o.e.m.", "default string", "system product name",
}
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
MAX_FIELD = 120


def clean(value: object) -> Optional[str]:
    """Normalise a hardware string.

    Device names come from firmware and plugged-in hardware, so they are treated
    as untrusted: control characters (terminal escapes) go, length is capped.
    """
    if value is None:
        return None
    text = _CONTROL.sub(" ", str(value)).strip()[:MAX_FIELD]
    return None if text.lower() in _PLACEHOLDERS else text


def to_int(value: object) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def to_float(value: object) -> Optional[float]:
    try:
        return float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def parse_key_values(text: str, separator: str = ":") -> dict[str, str]:
    """'key: value' lines into a dict; the first occurrence of a key wins."""
    result: dict[str, str] = {}
    for line in text.splitlines():
        key, found, value = line.partition(separator)
        if found:
            result.setdefault(key.strip(), value.strip().strip('"'))
    return result


def parse_lscpu(text: str) -> dict[str, str]:
    """`lscpu -J`. Newer versions nest rows under 'children', so walk the tree."""
    fields: dict[str, str] = {}
    stack = list(reversed(json.loads(text).get("lscpu", [])))
    while stack:
        row = stack.pop()
        key = str(row.get("field", "")).rstrip(":")
        if key and row.get("data") is not None:
            fields.setdefault(key, str(row["data"]))
        stack.extend(reversed(row.get("children", [])))
    return fields


def parse_lsblk(text: str) -> list[dict]:
    """`lsblk -J -b`. Old releases emit numbers and booleans as strings."""
    devices = []
    for row in json.loads(text).get("blockdevices", []):
        devices.append({
            "name": str(row.get("name", "")),
            "type": row.get("type"),
            "size": to_int(row.get("size")) or 0,
            "model": clean(row.get("model")),
            "rotational": str(row.get("rota")).lower() in ("1", "true"),
            "transport": clean(row.get("tran")),
            "removable": str(row.get("rm")).lower() in ("1", "true"),
        })
    return devices


def parse_lspci(text: str) -> list[dict[str, str]]:
    """`lspci -vmm -k`: blank-line separated records of 'Key:<tab>Value'."""
    records = (parse_key_values(block) for block in text.split("\n\n"))
    return [record for record in records if record.get("Class")]


def parse_nvidia_smi(text: str) -> list[dict]:
    gpus = []
    for row in csv.reader(io.StringIO(text), skipinitialspace=True):
        if len(row) == 3:
            mib = to_int(row[1])
            gpus.append({
                "name": clean(row[0]),
                "vram_bytes": mib * 1024 ** 2 if mib else None,
                "driver_version": clean(row[2]),
            })
    return gpus


def parse_dmidecode_memory(text: str) -> Optional[dict]:
    """`dmidecode -t memory`, parsed block by block.

    A global search for 'Size:' is wrong: newer versions also print
    'Volatile Size', 'Cache Size' and 'Logical Size' inside each device, which
    inflates the slot count. Only direct fields of each block are read.
    """
    max_bytes = 0
    declared_slots = 0
    slots: list[dict] = []
    for block in re.split(r"\n\s*\n", text):
        lines = block.splitlines()
        title = next((l.strip() for l in lines if l.strip() and not l.startswith(("Handle", "\t", "#"))), "")
        direct = "\n".join(l[1:] for l in lines if l.startswith("\t") and not l.startswith("\t\t"))
        fields = parse_key_values(direct)

        if title == "Physical Memory Array" and fields.get("Use", "System Memory") == "System Memory":
            max_bytes += parse_size(fields.get("Maximum Capacity", "")) or 0
            declared_slots += to_int(fields.get("Number Of Devices")) or 0
        elif title == "Memory Device":
            size = parse_size(fields.get("Size", ""))
            form_factor = clean(fields.get("Form Factor"))
            locator = clean(fields.get("Locator"))
            soldered = bool(size) and (
                form_factor == "Row Of Chips"
                or any(w in (locator or "").lower() for w in ("onboard", "on board", "soldered"))
            )
            slots.append({
                "locator": locator,
                "size_bytes": size,
                "type": clean(fields.get("Type")),
                "speed": clean(fields.get("Configured Memory Speed") or fields.get("Configured Clock Speed"))
                         or clean(fields.get("Speed")),
                "form_factor": form_factor,
                "manufacturer": clean(fields.get("Manufacturer")),
                "part_number": clean(fields.get("Part Number")),
                "soldered": soldered,
            })

    if not slots and not max_bytes:
        return None  # e.g. "No SMBIOS nor DMI entry point found"
    return {
        "slots": slots,
        "total_slots": len(slots) or declared_slots,
        "max_capacity_bytes": max_bytes or None,
    }

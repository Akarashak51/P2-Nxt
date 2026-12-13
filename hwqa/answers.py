"""Turn verified tool results into plain-language answers.

Nothing here invents a value: a missing field is reported as unknown.
"""

from __future__ import annotations

from hwqa.router import Intent
from hwqa.tools import ToolResult

TOPIC_TOOLS = {
    "memory": ["get_memory_usage", "get_memory_slots"],
    "cpu": ["get_cpu_info"],
    "gpu": ["get_gpu_info"],
    "storage": ["get_storage_devices"],
    "disk_space": ["get_disk_usage"],
    "battery": ["get_battery_info"],
    "thermal": ["get_thermal_info"],
    "network": ["get_network_adapters"],
    "audio": ["get_audio_info"],
    "usb": ["get_usb_devices"],
    "display": ["get_display_info"],
    "system": ["get_system_info"],
    "summary": ["get_system_info", "get_cpu_info", "get_memory_usage", "get_storage_devices", "get_gpu_info"],
}

SETUP_HINT = "To unlock it, run `sudo ./scripts/setup_dmidecode.sh` once, then ask again after about 30 seconds."


def _unknown(what: str, result: ToolResult) -> str:
    reason = f" ({result.note})" if result.note else ""
    return f"I don't know {what}: I couldn't read it from this system{reason}."


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def memory(results, intent: Intent) -> str:
    usage, slots = results["get_memory_usage"], results["get_memory_slots"]
    u, s = usage.data, slots.data
    upgrade = "upgrade" in intent.aspects

    if not s:
        lines = []
        if usage.ok:
            lines.append(f"The system has {u['usable']} of usable RAM" + (
                f", with {u['available']} available right now." if u["available"] else "."))
        hint = f" {SETUP_HINT}" if "root" in slots.note else ""
        lines.append(_unknown("the slot count, module details or maximum supported RAM", slots) + hint)
        return " ".join(lines)

    used, total = s["used_slots"], s["total_slots"]
    slot_text = f" in {used} of {total} slot{'s' if total != 1 else ''}" if used is not None else ""
    installed = f"You have {s['installed']} of RAM installed{slot_text}." if s["installed"] \
        else "I couldn't read the installed module sizes."

    if upgrade:
        return " ".join([installed, _upgrade_advice(s)])

    lines = [installed]
    modules = [m for m in s["modules"] if m["size"]]
    if modules and intent.aspects & {"type", "speed", "count"}:
        lines.append("Modules: " + "; ".join(
            " ".join(filter(None, [m["size"], m["type"], f"at {m['speed']}" if m["speed"] else None,
                                   f"in {m['locator']}" if m["locator"] else None]))
            for m in modules) + ".")
    if usage.ok and u["available"]:
        lines.append(f"Right now {u['used']} is in use and {u['available']} is available "
                     f"({u['used_percent']}% used).")
    return " ".join(lines)


def _upgrade_advice(s: dict) -> str:
    if not s["maximum"]:
        return "I don't know the maximum this board supports: the firmware doesn't report it."
    head = f"The firmware reports a maximum of {s['maximum']}"
    used, soldered, free = s["used_slots"], s["soldered_modules"], s["free_slots"]
    if s["headroom"] == "0 MB":
        return f"{head}, so you are already at the limit."
    if soldered and soldered == used and not free:
        return f"{head}, but the memory appears to be soldered with no empty slot, so it probably can't be upgraded."
    advice = f"{head}"
    if free:
        advice += f", so you can add up to {s['addable_without_removing']} without removing anything"
        advice += f" ({free} free slot{'s' if free != 1 else ''}"
        advice += f", about {s['per_slot_estimate']} per slot if split evenly)."
    else:
        advice += f". Every slot is full, so going higher means replacing modules (up to {s['headroom']} more)."
    return advice + " Check your model's manual before buying: firmware figures can be wrong."


def cpu(results, intent: Intent) -> str:
    result = results["get_cpu_info"]
    d = result.data
    if not result.ok or not d.get("model"):
        return _unknown("the CPU model", result)
    text = f"Your CPU is {d['model']}"
    details = [f"{d['cores']} physical cores" if d["cores"] else None,
               f"{d['threads']} threads" if d["threads"] else None,
               f"a maximum clock of {d['max_clock']}" if d["max_clock"] else None]
    details = [x for x in details if x]
    if details:
        text += f", with {_join(details)}"
    text += "."
    if "speed" in intent.aspects and not d["max_clock"]:
        text += " I don't know its maximum clock: the system doesn't report it."
    if "free" in intent.aspects:  # "usage", "used"
        text += " I don't measure live CPU load."
    if d["virtualization"]:
        text += f" Hardware virtualisation: {d['virtualization']}."
    return text


def gpu(results, intent: Intent) -> str:
    result = results["get_gpu_info"]
    if not result.ok:
        return _unknown("which GPU you have", result)
    parts = []
    for g in result.data["gpus"]:
        vendor, name = g["vendor"] or "", g["name"] or ""
        if vendor and name.lower().startswith(vendor.split()[0].lower()):
            vendor = ""  # avoid "NVIDIA Corporation NVIDIA GeForce"
        text = " ".join(filter(None, [vendor, name]))
        extra = [f"{g['vram']} VRAM" if g.get("vram") else None,
                 f"driver {g['driver']}" if g["driver"] else "no kernel driver bound",
                 f"version {g['driver_version']}" if g.get("driver_version") else None]
        parts.append(f"{text} ({', '.join(filter(None, extra))})")
    count = len(parts)
    text = f"You have {count} graphics adapter{'s' if count > 1 else ''}: {'; '.join(parts)}."
    if not any(g.get("vram") for g in result.data["gpus"]):
        text += " I don't know the VRAM size: the driver doesn't report it."
    if "upgrade" in intent.aspects:
        text += " I can't tell from system data whether the GPU is replaceable."
    return text


def _drive_type_verdict(drives: list[dict], asked: tuple) -> str:
    """Answer "is it X?" for the type actually asked about."""
    internal = [d for d in drives if not d["removable"] and not d["kind"].startswith("USB")]
    if not internal:
        return "I don't know: no internal drive was detected. "
    if all(d["kind"] == "virtual disk" for d in internal):
        return "I can't tell: this looks like a virtual machine, so the physical drive type is hidden. "
    # The connection (NVMe/SATA) is more specific than the medium: "SATA SSD?" asks about SATA.
    specific = [t for t in asked if t in ("nvme", "sata")] or [t for t in asked if t in ("ssd", "hdd")]
    if len(specific) != 1:  # "SSD or HDD?" is answered by the list itself
        return "Here is what each drive is. "
    wanted = specific[0]
    label = {"nvme": "an NVMe SSD", "sata": "a SATA drive", "ssd": "an SSD", "hdd": "a hard disk (HDD)"}[wanted]
    # kinds look like "NVMe SSD", "SATA HDD", "SSD": match whole words
    matches = [d["name"] for d in internal if wanted in d["kind"].lower().split()]
    if matches:
        return f"Yes, you have {label} ({', '.join(matches)}). "
    # "SSD"/"HDD" without a transport means lsblk didn't say how it is attached.
    if wanted == "sata" and any(d["kind"] in ("SSD", "HDD") for d in internal):
        return "I don't know whether it is SATA: the system doesn't report how the drive is attached. "
    return f"No, I didn't detect {label}. "


def storage(results, intent: Intent) -> str:
    result = results["get_storage_devices"]
    if not result.ok:
        return _unknown("what drives you have", result)
    drives = result.data["drives"]
    described = [f"{d['name']}: {d['size']} {d['kind']}" + (f" ({d['model']})" if d["model"] else "")
                 for d in drives]
    asked = tuple(t for t in intent.asked_types if t in ("nvme", "sata", "ssd", "hdd"))
    lead = _drive_type_verdict(drives, asked) if asked else ""
    text = lead + "Drives: " + "; ".join(described) + "."
    if "speed" in intent.aspects:
        text += " I don't know the read/write speed: I don't benchmark drives."
    if "upgrade" in intent.aspects:
        text += " I can't tell from system data whether there is a spare M.2 or SATA bay."
    return text


def disk_space(results, _intent) -> str:
    result = results["get_disk_usage"]
    if not result.ok:
        return _unknown("how much disk space is free", result)
    return "Disk space: " + "; ".join(
        f"{v['mountpoint']} has {v['free']} free of {v['total']} ({v['used_percent']}% used, {v['filesystem']})"
        for v in result.data["volumes"]) + "."


def battery(results, intent: Intent) -> str:
    result = results["get_battery_info"]
    if not result.ok:
        return _unknown("the battery state", result)
    parts = []
    for b in result.data["batteries"]:
        facts = [f"{b['charge_percent']}% charged" if b["charge_percent"] is not None else None,
                 b["status"].lower() if b["status"] else None,
                 f"health {b['health_percent']}% of design capacity" if b["health_percent"] else None,
                 f"{b['cycle_count']} charge cycles" if b["cycle_count"] else None]
        text = f"{b['name']}: {', '.join(filter(None, facts))}"
        if "health" in intent.aspects and not b["health_percent"]:
            text += " (health unknown: design capacity isn't reported)"
        parts.append(text)
    return "; ".join(parts) + "."


def thermal(results, intent: Intent) -> str:
    result = results["get_thermal_info"]
    if not result.ok:
        return _unknown("the temperature", result)
    sensors = sorted(result.data["temperatures"], key=lambda s: -s["celsius"])
    lines = []
    if intent.about_gpu and not any(k in s["sensor"].lower() for s in sensors for k in ("gpu", "nouveau", "radeon")):
        lines.append("I don't know the GPU temperature: no GPU sensor is exposed.")
    if sensors:
        lines.append("Hottest sensors: " + ", ".join(f"{s['sensor']} {s['celsius']} °C" for s in sensors[:4]) + ".")
    if result.data["fans"]:
        lines.append("Fans: " + ", ".join(f"{f['rpm']} RPM ({f['fan']})" for f in result.data["fans"]) + ".")
    return " ".join(lines)


def network(results, intent: Intent) -> str:
    result = results["get_network_adapters"]
    if not result.ok:
        return _unknown("which network adapters you have", result)
    found = {a["kind"] for a in result.data["adapters"]}
    missing = "".join(f"No {kind} adapter was detected. " for kind in ("Wi-Fi", "Ethernet")
                      if kind.lower().replace("-", "") in intent.asked_types and kind not in found)
    return missing + "Network adapters: " + "; ".join(
        f"{a['kind']} {a['interface']} ({a['state'] or 'state unknown'}"
        + (f", driver {a['driver']}" if a["driver"] else "")
        + (f", {a['link_speed']}" if a["link_speed"] else "") + ")"
        for a in result.data["adapters"]) + "."


def audio(results, _intent) -> str:
    result = results["get_audio_info"]
    return "Sound cards: " + "; ".join(result.data["cards"]) + "." if result.ok \
        else _unknown("which sound card you have", result)


def usb(results, _intent) -> str:
    result = results["get_usb_devices"]
    if not result.ok:
        return "I found no named USB devices connected."
    return "Connected USB devices: " + "; ".join(
        " ".join(filter(None, [d["manufacturer"], d["product"]])) for d in result.data["devices"]) + "."


def display(results, _intent) -> str:
    result = results["get_display_info"]
    if not result.ok:
        return _unknown("the screen resolution", result)
    return " ".join(
        f"{'Built-in screen' if s['built_in'] else 'External screen'} on {s['connector']}: "
        f"{s['resolution'] or 'resolution unknown'}." for s in result.data["screens"])


def system(results, _intent) -> str:
    result = results["get_system_info"]
    if not result.ok:
        return _unknown("the system details", result)
    d = result.data
    name = " ".join(filter(None, [d["vendor"], d["model"]])) or "a model the firmware doesn't name"
    lines = [f"This is {name}."]
    if d["os"]:
        lines.append(f"It runs {d['os']}" + (f" with kernel {d['kernel']}" if d["kernel"] else "") + ".")
    if d["bios_version"]:
        lines.append(f"BIOS {d['bios_version']}" + (f" ({d['bios_date']})" if d["bios_date"] else "") + ".")
    if d["uptime"]:
        lines.append(f"Up for {d['uptime']}.")
    return " ".join(lines)


def summary(results, intent: Intent) -> str:
    memory_line = results["get_memory_usage"]
    lines = [system(results, intent), cpu(results, Intent()),
             f"Usable RAM: {memory_line.data['usable']}." if memory_line.ok else _unknown("the RAM size", memory_line),
             storage(results, Intent()), gpu(results, Intent())]
    return "\n".join(lines)


COMPOSERS = {
    "memory": memory, "cpu": cpu, "gpu": gpu, "storage": storage, "disk_space": disk_space,
    "battery": battery, "thermal": thermal, "network": network, "audio": audio, "usb": usb,
    "display": display, "system": system, "summary": summary,
}


def compose(intent: Intent, results: dict[str, ToolResult]) -> str:
    return "\n".join(COMPOSERS[topic](results, intent) for topic in intent.topics)

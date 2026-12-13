"""Deterministic question understanding.

Used when no local model is running, and as the safety net when one is. Keyword
lookup is a hash table, so routing costs O(tokens) however many topics exist.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

TOPIC_KEYWORDS = {
    "memory": "ram memory ddr dimm swap sodimm",
    "cpu": "cpu processor core cores thread threads ghz clock virtualization virtualisation architecture",
    "gpu": "gpu graphics vram nvidia radeon cuda",
    "storage": "ssd hdd nvme sata drive drives disk disks storage",
    "battery": "battery charge charging charged plugged",
    "thermal": "temperature temperatures temp temps hot overheating thermal heat fan fans",
    "network": "wifi ethernet network lan wireless",
    "audio": "audio sound speaker speakers soundcard microphone",
    "usb": "usb peripherals webcam camera",
    "disk_space": "space filesystem format",
    "display": "screen display resolution monitor monitors",
    "system": "laptop computer machine model manufacturer vendor bios firmware kernel distro os linux motherboard uptime reboot boot booted",
    "summary": "specs specification specifications overview summary configuration hardware",
}
KEYWORD_INDEX = {word: topic for topic, words in TOPIC_KEYWORDS.items() for word in words.split()}

ASPECT_KEYWORDS = {
    "upgrade": "upgrade upgradable upgradeable add expand increase maximum max slot slots install",
    "free": "free left available used usage full space remaining",
    "speed": "speed fast faster frequency clock mhz ghz",
    "type": "type kind nvme sata ssd hdd ddr ddr3 ddr4 ddr5",
    "count": "many count number cores threads",
    "health": "health healthy wear degraded cycles cycle",
    "driver": "driver drivers",
}
ASPECT_INDEX: dict[str, set[str]] = {}
for _aspect, _words in ASPECT_KEYWORDS.items():
    for _word in _words.split():
        ASPECT_INDEX.setdefault(_word, set()).add(_aspect)

PRONOUNS = {"it", "its", "that", "this", "those", "them", "they", "more"}
# "and ..." only signals a follow-up at the start: "weather and news" is not one.
OPENERS = ("and ", "also ", "what about ", "how about ")

# Things no tool can read. Saying so beats guessing.
UNSUPPORTED = {
    "warranty": "warranty status",
    "price": "prices",
    "cost": "prices",
    "worth": "resale value",
    "serial": "serial numbers (deliberately never read, for privacy)",
    "purchased": "purchase dates",
    "password": "passwords",
    "fps": "game performance",
    "benchmark": "benchmark results",
    "run": "whether particular software or games will run well",
    "bluetooth": "Bluetooth adapters",
    "refresh": "the screen refresh rate",
    "old": "how old the machine is (ask for the BIOS date for a rough clue)",
}
# A request to act, not to read. "CPU & GPU" or "last reboot" must not match.
DESTRUCTIVE = re.compile(
    r"\brm\s+-|\$\(|\bsudo\s|\bmkfs\b"
    r"|(?:;|\||&&|`)\s*(?:rm|reboot|shutdown|curl|wget|sh|bash|cat|dd|chmod|kill)\b"
    r"|^\s*(?:(?:please|can you|could you|now)\s+)*(?:delete|erase|wipe|format|shutdown|shut down|reboot|overclock)\b"
)
GPU_MEMORY = re.compile(
    r"\b(?:gpu|graphics(?: card)?|video card)(?:'s)? memory\b|\bmemory\b.*\b(?:gpu|graphics|video card)\b"
)
_TOKEN = re.compile(r"[a-z0-9]+")
_FUZZY_CANDIDATES = [w for w in KEYWORD_INDEX if len(w) >= 5]


@dataclass
class Intent:
    topics: list[str] = field(default_factory=list)
    aspects: set[str] = field(default_factory=set)
    follow_up: bool = False
    unsupported: str = ""
    destructive: bool = False
    greeting: bool = False
    about_gpu: bool = False
    asked_types: tuple = ()


def _tokens(question: str) -> list[str]:
    text = question.lower().replace("wi-fi", "wifi").replace("hard disk", "hdd")
    return _TOKEN.findall(text)


def classify(question: str, previous_topics: list[str]) -> Intent:
    if DESTRUCTIVE.search(question.lower()):
        return Intent(destructive=True)

    tokens = _tokens(question)
    intent = Intent()
    topics: dict[str, None] = {}  # insertion-ordered set
    for token in tokens:
        intent.aspects |= ASPECT_INDEX.get(token, set())
        intent.unsupported = intent.unsupported or UNSUPPORTED.get(token, "")
        topic = KEYWORD_INDEX.get(token)
        if topic is None and len(token) >= 5 and token not in ASPECT_INDEX:  # typos: "procesor"
            close = difflib.get_close_matches(token, _FUZZY_CANDIDATES, n=1, cutoff=0.86)
            topic = KEYWORD_INDEX[close[0]] if close else None
        if topic:
            topics[topic] = None

    if "video card" in " ".join(tokens):
        topics["gpu"] = None

    if GPU_MEMORY.search(question.lower()):  # VRAM, not system RAM
        topics.pop("memory", None)
        topics["gpu"] = None
    intent.about_gpu = "gpu" in topics
    intent.asked_types = tuple(t for t in ("nvme", "sata", "ssd", "hdd", "wifi", "ethernet") if t in tokens)

    # "my laptop's RAM" is about RAM, not about the laptop.
    if len(topics) > 1:
        topics.pop("system", None)
        topics.pop("summary", None)
    if {"filesystem", "format"} & set(tokens):  # "disk format" means filesystem
        topics.pop("storage", None)
    if "memory" in topics:  # "space for more RAM"
        topics.pop("disk_space", None)
    if "thermal" in topics:  # "CPU temperature" is a sensor question
        topics.pop("cpu", None)
        topics.pop("gpu", None)

    if not topics and previous_topics and len(tokens) <= 10:
        if PRONOUNS & set(tokens) or " ".join(tokens).startswith(OPENERS) or intent.aspects:
            topics = dict.fromkeys(previous_topics)
            intent.follow_up = True
            intent.about_gpu = "gpu" in topics

    # "slot" or "add more" with no noun means memory.
    if not topics and "upgrade" in intent.aspects and {"slot", "slots"} & set(tokens):
        topics["memory"] = None

    if "free" in intent.aspects and "storage" in topics:
        topics = dict.fromkeys("disk_space" if t == "storage" else t for t in topics)
    if "disk_space" in topics and "free" not in intent.aspects and intent.aspects:
        topics = dict.fromkeys("storage" if t == "disk_space" else t for t in topics)

    intent.topics = list(topics)
    intent.greeting = not topics and tokens[:1] in (["hi"], ["hello"], ["hey"], ["thanks"])
    return intent

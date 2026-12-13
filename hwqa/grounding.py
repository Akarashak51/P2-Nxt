"""Reject model answers that contain facts the tools did not return.

Every number (with its unit) and every hardware keyword in an answer must appear
in the tool output. The user's question is deliberately not evidence, or a model
could agree with a wrong premise ("do I have 32 GB?"). O(answer + evidence).
This catches invented specs; it cannot prove that the sentence around a correct
number is right, which is why the raw data is always shown alongside.
"""

from __future__ import annotations

import re

_QUANTITY = re.compile(
    r"(?<![A-Za-z\d.])(\d+(?:\.\d+)?)\s*(tib|gib|mib|tb|gb|mb|ghz|mhz|mt/s|mb/s|%|°c|rpm)?(?![\d])",
    re.IGNORECASE,
)
_TERMS = re.compile(r"\b(nvme|sata|ssd|hdd|emmc|lpddr\d?x?|ddr\d|intel|amd|nvidia)\b", re.IGNORECASE)
_LIST_MARKER = re.compile(r"^\s*\d+[.)]\s+", re.MULTILINE)


def _quantities(text: str) -> set[tuple[float, str]]:
    return {(float(n), unit.lower().replace("ib", "b")) for n, unit in _QUANTITY.findall(text)}


def unsupported_claims(answer: str, evidence: str) -> list[str]:
    """Return claims in `answer` that `evidence` does not back up."""
    known = _quantities(evidence)
    known_numbers = {number for number, _ in known}
    bad = [
        f"{number:g}{unit}"
        for number, unit in sorted(_quantities(_LIST_MARKER.sub("", answer)))
        # a unit must match exactly; a bare number only needs to exist
        if ((number, unit) not in known if unit else number not in known_numbers)
    ]
    known_terms = {m.lower() for m in _TERMS.findall(evidence)}
    bad += sorted({m.lower() for m in _TERMS.findall(answer)} - known_terms)
    return bad

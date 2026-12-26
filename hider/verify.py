"""A second look at the outbound request, independent of the tiers.

It shares no pattern with ``recognizers.py`` on purpose: a rule that is wrong
there must not be wrong here too. It reads every string of the serialized
request and names the kind of anything it finds, never the value. It is
narrow: no IP addresses, phones, hosts, users or names, whose shapes would
refuse ordinary log traffic.
"""

from __future__ import annotations

import json
import re

_EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
_CARD = re.compile(r"(?<![\w-])(?:\d[ -]?){15}\d(?![\w-])")
_SHAPES = {
    "ssn": re.compile(r"(?<![\w-])\d{3}-\d\d-\d{4}(?![\w-])"),
    "mac": re.compile(r"(?<![\w:-])[\da-fA-F]{2}(?::[\da-fA-F]{2}){5}(?![\w:-])"),
    "jwt": re.compile(r"eyJ[\w-]{8,}\.[\w-]{8,}"),
    "private_key": re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
    "aws_key_id": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
}


def _luhn(digits: str) -> bool:
    odd = sum(map(int, digits[-1::-2]))
    even = sum(sum(divmod(2 * int(d), 10)) for d in digits[-2::-2])
    return (odd + even) % 10 == 0


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def findings(serialized: bytes) -> list[str]:
    found = set()
    for text in _strings(json.loads(serialized)):
        found.update(kind for kind, rx in _SHAPES.items() if rx.search(text))
        if any(not m.group(1).rstrip(".").endswith((".example", ".example.org",
                                                    ".example.com", ".example.net"))
               for m in _EMAIL.finditer(text)):
            found.add("email")
        if any(_luhn(re.sub(r"\D", "", m.group(0))) for m in _CARD.finditer(text)):
            found.add("card")
    return sorted(found)

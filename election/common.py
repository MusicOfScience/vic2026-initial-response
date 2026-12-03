"""Shared transport, timestamps and validation for the 2026 desk."""

import json
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

MELBOURNE = ZoneInfo("Australia/Melbourne")
ELECTION_DAY = datetime(2026, 11, 28, tzinfo=MELBOURNE)
MAX_BYTES = 4 * 1024 * 1024


class Invalid(ValueError):
    pass


class NetworkFailure(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def log(event, **fields):
    print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)


def fetch(url):
    request = Request(url, headers={
        "User-Agent": "VictorianElectionLiveDesk/1.0 (github.com/MusicOfScience/vic2026-initial-response)",
        "Cache-Control": "no-cache",
    })
    for attempt in range(1, 3):
        try:
            deadline = time.monotonic() + 10
            with urlopen(request, timeout=8) as response:
                body = bytearray()
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("response exceeded its time budget")
                    chunk = response.read1(min(65536, MAX_BYTES + 1 - len(body)))
                    if not chunk:
                        return bytes(body)
                    body.extend(chunk)
                    require(len(body) <= MAX_BYTES, "response exceeds size limit")
        except HTTPError as exc:
            problem = f"HTTP {exc.code}"
            retryable = exc.code in {408, 429, 500, 502, 503, 504}
            exc.close()
        except (OSError, URLError, HTTPException) as exc:
            problem = f"{type(exc).__name__}: {exc}"
            retryable = True
        log("network_attempt_failed", source=url, attempt=attempt, reason=problem)
        if not retryable or attempt == 2:
            raise NetworkFailure(f"{problem} ({url})")
        time.sleep(1)


def stamp(value):
    parsed = datetime.fromisoformat(value)
    require(parsed.tzinfo is not None, "timestamp needs an offset")
    return parsed.astimezone(MELBOURNE)


def local_time(value, fmt):
    naive = datetime.strptime(value, fmt)
    first = naive.replace(tzinfo=MELBOURNE)
    second = first.replace(fold=1)
    require(first.utcoffset() == second.utcoffset(), "ambiguous or nonexistent Melbourne time")
    return first


def display_time(value):
    return f"{value.day} {value:%B, %H:%M:%S %Z}"


def integer(value):
    if isinstance(value, str):
        require(re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", value), f"invalid count {value!r}")
        value = int(value.replace(",", ""))
    require(type(value) is int and value >= 0, f"invalid count {value!r}")
    return value


def percent(value):
    number = float(str(value).removesuffix("%"))
    require(math.isfinite(number) and 0 <= number <= 100, f"invalid percentage {value!r}")
    return number


def check_share(value, votes, total, places):
    number = percent(value)
    require(0 <= votes <= total, "numerator exceeds denominator")
    expected = 100 * votes / total if total else 0
    require(abs(number - expected) <= 0.5 * 10 ** -places + 1e-8,
            f"percentage {number} disagrees with {votes}/{total}")


def unique(values, label):
    names = [value.strip().casefold() for value in values]
    require(all(names) and len(names) == len(set(names)), f"empty or duplicate {label}")


def party(name):
    return {
        "": "Independent",
        "Australian Labor Party": "Labor",
        "Labor Party": "Labor",
        "The Greens": "Greens",
        "Liberal/National": "Coalition",
        "Liberal / The Nationals": "Coalition",
        "One Nation Victoria": "One Nation",
    }.get(name, name)


def candidate(name):
    surname, given = name.split(",", 1)
    return f"{given.strip()} {surname.title()}"


@dataclass(frozen=True)
class Observation:
    as_of: datetime
    source: str
    data: dict


@dataclass
class Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)

    def text(self):
        parts = (child.text() if isinstance(child, Node) else child for child in self.children)
        return " ".join(" ".join(parts).split())

    def find(self, tag=None, **attrs):
        for child in self.children:
            if isinstance(child, Node):
                if (tag is None or child.tag == tag) and all(
                    key in child.attrs and (
                        value in child.attrs[key].split() if key == "class" else child.attrs[key] == value
                    ) for key, value in attrs.items()
                ):
                    yield child
                yield from child.find(tag, **attrs)

    def one(self, tag=None, **attrs):
        items = list(self.find(tag, **attrs))
        require(len(items) == 1, f"expected one {tag or 'element'} {attrs}, found {len(items)}")
        return items[0]


class Document(HTMLParser):
    """Read source-specific HTML structures and embedded JSON."""

    VOID = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, body):
        super().__init__()
        self.root = Node("document")
        self.stack = [self.root]
        self.feed(body.decode("utf-8-sig") if isinstance(body, bytes) else body)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {key: value or "" for key, value in attrs})
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def cells(row, tag="td"):
    return [cell.text() for cell in row.find(tag)]

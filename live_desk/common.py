"""Shared input validation, HTML extraction and bounded HTTP transport."""

import json
import re
import time
from datetime import datetime
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

MELBOURNE = ZoneInfo("Australia/Melbourne")
MAX_BYTES = 4_000_000


class Invalid(ValueError):
    pass


class NetworkError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def timestamp(value):
    result = datetime.fromisoformat(value)
    require(result.utcoffset() is not None, "source timestamp lacks an offset")
    return result.astimezone(MELBOURNE)


def local_timestamp(value, fmt):
    parsed = datetime.strptime(value, fmt)
    first = parsed.replace(tzinfo=MELBOURNE)
    require(first.utcoffset() == first.replace(fold=1).utcoffset(),
            "ambiguous or nonexistent Melbourne timestamp")
    return first


def integer(value):
    require(type(value) is int or isinstance(value, str) and
            re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)", value),
            f"invalid count {value!r}")
    result = int(str(value).replace(",", ""))
    require(result >= 0, "negative count")
    return result


def percentage(value):
    result = float(str(value).removesuffix("%"))
    require(0 <= result <= 100, "percentage outside 0–100")
    return result


def share(votes, total):
    require(0 <= votes <= total, "numerator exceeds denominator")
    return 100 * votes / total if total else 0


def check_share(value, votes, total, decimals=2):
    require(abs(percentage(value) - share(votes, total)) <= 0.5 * 10 ** -decimals + 1e-9,
            f"share {value} inconsistent with {votes}/{total}")


def emit(event, **fields):
    print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)


def fetch(url, *, attempts=3, timeout=12, opener=urlopen, pause=time.sleep):
    for attempt in range(1, attempts + 1):
        try:
            request = Request(url, headers={"User-Agent": "Victoria-Election-Live-Desk/1.0",
                                            "Cache-Control": "no-cache"})
            with opener(request, timeout=timeout) as response:
                body = response.read(MAX_BYTES + 1)
                require(len(body) <= MAX_BYTES, "response exceeds size limit")
                return body
        except (OSError, HTTPException) as exc:
            emit("request_failed", url=url, attempt=attempt, reason=str(exc))
            retry = not isinstance(exc, HTTPError) or exc.code in {408, 429, 500, 502, 503, 504}
            if attempt == attempts or not retry:
                raise NetworkError(str(exc)) from exc
            pause(attempt)


class Node:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parts = []

    def raw(self):
        return "".join(part if isinstance(part, str) else part.raw() for part in self.parts)

    def text(self):
        return " ".join(self.raw().split())

    def find(self, tag=None, *, css=None, **attrs):
        for node in self.parts:
            if isinstance(node, Node):
                if (tag is None or node.tag == tag) and (
                    css is None or css in node.attrs.get("class", "").split()
                ) and all(node.attrs.get(k) == v for k, v in attrs.items()):
                    yield node
                yield from node.find(tag, css=css, **attrs)


def one(nodes):
    matches = list(nodes)
    require(len(matches) == 1, f"expected one matching source element, got {len(matches)}")
    return matches[0]


class Document(HTMLParser):
    VOID = set("area base br col embed hr img input link meta param source track wbr".split())
    BREAKS = VOID | set("p div li h1 h2 h3 td th".split())

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = Node("document")
        self.stack = [self.root]
        self.feed(html.decode("utf-8-sig") if isinstance(html, bytes) else html)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
        self.stack[-1].parts.append(node)
        if tag not in self.VOID:
            self.stack.append(node)
        else:
            self.stack[-1].parts.append(" ")

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                if tag in self.BREAKS:
                    self.stack[-1].parts.append(" ")
                break

    def handle_data(self, data):
        self.stack[-1].parts.append(data)


def table_rows(table):
    return [
        [cell for cell in row.parts if isinstance(cell, Node) and cell.tag in {"td", "th"}]
        for row in table.find("tr")
    ]

"""ABC media calls, likely seats and modelled Ivanhoe preferences."""

import json
import re
from collections import Counter

from .common import (
    Document, Observation, cells, check_share, integer, local_time, party, percent, require,
    stamp, unique,
)

BASE = "https://www.abc.net.au/news/elections/vic/2026/"
ASSEMBLY = BASE + "results/party-totals"
COUNCIL = BASE + "guide/lc-results"
IVANHOE = BASE + "guide/ivan"


def component(body, name):
    script = Document(body).root.one("script", id="__NEXT_DATA__")
    page = json.loads("".join(script.children))["props"]["pageProps"]["channelpage"]

    def components(entries):
        for entry in entries:
            value = entry["component"]
            if value["name"] == name:
                yield value["props"]
            yield from components(value["props"].get("children", []))

    props, = components(page["components"])
    return props


def seat_allocation(rows, house_size):
    unique((row["party"] for row in rows), "allocation parties")
    allocated = sum(integer(r["won"]) + integer(r["likely"]) for r in rows)
    require(allocated <= house_size and all(r["party"] != "Unallocated" for r in rows),
            f"seat allocations exceed or conflict with {house_size} seats")
    return house_size - allocated


def assembly(body):
    props = component(body, "ElectionPartyTotalResults")
    meta = props["refetchParams"]["props"]["meta"]
    require(str(meta["year"]) == "2026" and meta["state"] == "vic"
            and meta["chamberCode"] == "Assembly" and meta["totalSeats"] == 88,
            "unexpected ABC Assembly election")
    result = props["results"]
    as_of = stamp(result["updated"])
    statewide = result["totals"]["accumulatedParties"]["ALL"]
    require(statewide["name"] == "Statewide" and percent(statewide["countedPct"]) == percent(result["counted"]),
            "inconsistent ABC statewide count basis")
    rows = []
    for row in statewide["data"]:
        rows.append(dict(party=party(row["name"]), won=integer(row["seatsWon"]), likely=0))
    require(bool(rows), "empty ABC Assembly allocation")
    unallocated = seat_allocation(rows, 88)
    require(percent(result["counted"]) > 0 or unallocated == 88, "ABC allocated seats with no counted votes")
    return Observation(as_of, ASSEMBLY, {
        "kind": "media_calls", "rows": sorted(rows, key=lambda row: row["party"]),
        "unallocated": unallocated, "counted_pct": percent(result["counted"]),
    })


def council(body):
    html = component(body, "ElectionGuide")["html"]
    root = Document(html).root.one("div", **{"data-eg-electorate-id": "lc"})
    status = cells(root.one("p", **{"class": "lcr-status"}), "span")
    counted, updated = status
    require(counted.endswith("% counted") and updated.startswith("Updated "), "missing ABC Council count time")
    date = updated.removeprefix("Updated ")
    # The guide omits the year. Its election edition spans November 2026
    # through the following year's corrections.
    if re.search(r" \d{4}$", date):
        as_of = local_time(date, "%I:%M%p, %d %b %Y")
    else:
        year = 2026 if date.endswith(("Nov", "Dec")) else 2027
        as_of = local_time(f"{date} {year}", "%I:%M%p, %d %b %Y")
    require("40 members will be elected: 5 from each of 8 regions" in root.text(),
            "unexpected ABC Council seat universe")

    summary = {}
    remaining = None
    for item in root.one("ul", **{"class": "lcr-parties"}).find("li"):
        name = party(item.one("span", **{"class": "lcr-pname"}).text())
        seats = item.one("span", **{"class": "lcr-seats"})
        icons = list(seats.find("i"))
        likely = len(list(seats.find("i", **{"class": "likely"})))
        require(name not in summary and integer(item.one("span", **{"class": "lcr-badge"}).text()) == len(icons),
                "ABC Council summary seat total disagrees with allocation")
        if name == "Seats remaining":
            require(remaining is None and likely == 0, "invalid ABC remaining-seat summary")
            remaining = len(icons)
            continue
        summary[name] = (len(icons) - likely, likely)

    rows = []
    for row in root.one("table", **{"class": "lcr-count"}).one("tbody").find("tr"):
        name = party(row.one("td", **{"class": "electorate"}).text())
        result = row.one("td", **{"class": "lcr-won"})
        icons = list(result.find("i"))
        likely = len(list(result.find("i", **{"class": "likely"})))
        require(integer(result.one("span", **{"class": "n"}).text()) == len(icons),
                "ABC Council row seat total disagrees with allocation")
        require(summary.get(name, (0, 0)) == (len(icons) - likely, likely),
                "ABC Council party table disagrees with its summary")
        rows.append(dict(party=name, won=len(icons) - likely, likely=likely))
    require(bool(rows) and summary.keys() <= {row["party"] for row in rows}, "incomplete ABC Council allocation")
    unallocated = seat_allocation(rows, 40)
    require(remaining is None or remaining == unallocated,
            "ABC remaining-seat summary disagrees with party allocations")
    cards = list(root.find("div", **{"class": "lcr-card"}))
    unique((card.one("h3").text() for card in cards), "ABC Council regions")
    require(len(cards) == 8, "missing ABC Council regional allocations")
    regional_won, regional_likely = Counter(), Counter()
    open_seats = 0
    for card in cards:
        total = 0
        for line in card.one("ul").find("li"):
            name, count = cells(line, "span")
            if name == "In doubt":
                open_seats += integer(count)
                total += integer(count)
                continue
            match = re.fullmatch(r"(?:(\d+) \+ )?(\d+) likely", count)
            won, likely = (int(match[1] or 0), int(match[2])) if match else (integer(count), 0)
            regional_won[party(name)] += won
            regional_likely[party(name)] += likely
            total += won + likely
        require(total == 5, "ABC Council region must allocate five seats")
    require(open_seats == unallocated
            and regional_won == Counter({r["party"]: r["won"] for r in rows})
            and regional_likely == Counter({r["party"]: r["likely"] for r in rows}),
            "ABC Council regions do not reconcile to statewide allocations")
    return Observation(as_of, COUNCIL, {
        "kind": "media_won_or_likely", "rows": sorted(rows, key=lambda row: row["party"]),
        "unallocated": unallocated, "counted_pct": percent(counted.removesuffix(" counted")),
    })


def ivanhoe(body):
    result = component(body, "ElectionElectorateResults")["results"]
    require(result["code"] == "IVAN" and result["state"] == "vic", "unexpected ABC district")
    as_of = stamp(result["updated"])
    total, informal = integer(result["totalVotes"]), integer(result["informalVotes"])
    formal = total - informal
    require(formal >= 0 and sum(integer(r["simple"]["votes"]) for r in result["runners"]) == formal,
            "ABC Ivanhoe primary votes do not reconcile")
    paired = result["swingDial"]
    require(len(paired) == 2 and all(row["predicted2CP"] for row in paired),
            "ABC Ivanhoe modelled pairing unavailable")
    rows = []
    for row in paired:
        estimate = row["predicted2CP"]
        votes = integer(estimate["votes"])
        check_share(estimate["pct"], votes, formal, 1)
        rows.append(dict(candidate=row["name"], party=party(row["party"]["short"]), votes=votes,
                         pct=percent(estimate["pct"])))
    unique((row["candidate"] for row in rows), "ABC modelled candidates")
    require(formal > 0 and sum(row["votes"] for row in rows) == formal, "ABC modelled ballot total disagrees")
    return Observation(as_of, IVANHOE, {
        "kind": "modelled_2cp", "formal": formal, "rows": rows,
    })

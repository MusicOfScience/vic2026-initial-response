"""ABC media allocations and model estimates from its public results pages."""

import json
import re
from collections import Counter

from .common import (Document, check_share, integer, local_timestamp, one,
                     percentage, require, share, timestamp)

BASE = "https://www.abc.net.au/news/elections/vic/2026/"
ASSEMBLY = BASE + "results/party-totals"
COUNCIL = BASE + "guide/lc-results"
IVANHOE = BASE + "guide/ivan"
LABELS = {"LIB": "Coalition", "NAT": "Coalition", "ALP": "Labor",
          "GRN": "Greens", "ONP": "One Nation", "VS": "Victorian Socialists", "IND": "Independent"}
REGIONS = {"Western Metropolitan", "Northern Metropolitan", "North-Eastern Metropolitan",
           "Southern Metropolitan", "South-Eastern Metropolitan", "Western Victoria",
           "Northern Victoria", "Eastern Victoria"}


def component(body, name, prop):
    node = one(Document(body).root.find("script", id="__NEXT_DATA__", type="application/json"))
    data = json.loads(node.raw())

    def search(item):
        if isinstance(item, dict):
            if item.get("name") == name and prop in item.get("props", {}):
                yield item["props"]
            for child in item.values():
                yield from search(child)
        elif isinstance(item, list):
            for child in item:
                yield from search(child)

    return one(search(data["props"]["pageProps"]))


def assembly(body):
    props = component(body, "ElectionPartyTotalResults", "results")
    require(props["state"] == "vic" and str(props["year"]) == "2026", "wrong ABC election")
    result = props["results"]
    data = result["totals"]["parties"]["ALL"]["data"]
    require(data and len({party["code"] for party in data}) == len(data), "duplicate or missing ABC parties")
    formal = sum(integer(party["voteCount"]) for party in data)
    seats = Counter()
    votes = {}
    for party in data:
        count = integer(party["voteCount"])
        # ABC's display can round at two decimal places before rounding to one.
        require(abs(percentage(party["vote"]) - share(count, formal)) <= 0.055000001,
                "ABC Assembly party share disagrees with formal votes")
        code = party["code"]
        votes[code] = count
        seats[LABELS.get(code, party["name"])] += integer(party["seatsWon"])
    require(0 <= sum(seats.values()) <= 88, "ABC Assembly allocations exceed 88 seats")
    counted = percentage(result["counted"])
    require(formal > 0 or counted == 0 and not sum(seats.values()), "empty ABC Assembly results")
    return {"as_of": timestamp(result["updated"]).isoformat(), "source": ASSEMBLY,
            "counted_pct": counted, "formal": formal, "votes": votes, "won": dict(seats),
            "likely": {}, "unallocated": 88 - sum(seats.values())}


def council(body):
    guide = Document(component(body, "ElectionGuide", "html")["html"]).root
    require(len(list(guide.find(**{"data-eg-electorate-id": "lc"}))) == 1, "wrong ABC Council guide")
    text = one(guide.find(css="lcr-status")).text()
    match = re.fullmatch(r"([\d.]+)% counted\s*Updated (\d{1,2}:\d{2}[ap]m, \d{1,2} [A-Za-z]{3})", text)
    require(match, "ABC Council results timestamp missing")
    as_of = local_timestamp(match[2] + " 2026", "%I:%M%p, %d %b %Y")
    party_list = one(guide.find("ul", css="lcr-parties"))
    won, likely = {}, {}
    for party in party_list.find("li"):
        name = council_party(one(party.find(css="lcr-pname")).text())
        badge = integer(one(party.find(css="lcr-badge")).text())
        description = one(party.find(css="lcr-psub")).text()
        split = re.fullmatch(r"(\d+) won(?:, (\d+) likely)?|(\d+) likely", description)
        require(split and name not in won, "invalid or duplicated Council party allocation")
        won[name] = integer(split[1] or "0")
        likely[name] = integer(split[2] or split[3] or "0")
        require(won[name] + likely[name] == badge, "Council seat badge disagrees")
    cards = {}
    regional_won, regional_likely = Counter(), Counter()
    for card in guide.find(css="lcr-card"):
        name = one(card.find("h3")).text()
        require(name in REGIONS and name not in cards, "wrong or duplicate ABC Council region")
        counts = {}
        for item in one(card.find("ul")).find("li"):
            label, value = [span.text() for span in item.find("span")]
            label = council_party(label)
            require(label not in counts, "duplicate regional seat party")
            split = re.fullmatch(r"(\d+) \+ (\d+) likely|(\d+) likely|(\d+)", value)
            require(split, "invalid regional seat count")
            certain = integer(split[1] or split[4] or "0")
            projected = integer(split[2] or split[3] or "0")
            if label != "In doubt":
                regional_won[label] += certain
                regional_likely[label] += projected
            counts[label] = certain + projected
        require(sum(counts.values()) == 5, "ABC Council region does not reconcile to 5 seats")
        cards[name] = counts
    unallocated = 40 - sum(won.values()) - sum(likely.values())
    require(set(cards) == REGIONS and regional_won == Counter(won) and regional_likely == Counter(likely)
            and unallocated == sum(card.get("In doubt", 0) for card in cards.values()),
            "ABC Council allocations do not reconcile to 40 seats")
    return {"as_of": as_of.isoformat(), "source": COUNCIL, "counted_pct": percentage(match[1]),
            "won": won, "likely": likely, "unallocated": unallocated, "regions": cards}


def council_party(name):
    require(bool(name), "empty ABC Council party")
    return "Coalition" if name == "Liberal/National" else name


def ivanhoe(body):
    props = component(body, "ElectionElectorateResults", "results")
    result = props["results"]
    require(result["code"] == "IVAN" and props["state"] == "vic" and str(props["year"]) == "2026",
            "wrong ABC district")
    model = []
    for row in result["afterPrefs"]:
        estimate = row.get("predicted2CP")
        if estimate:
            model.append({"candidate": row["name"], "party": row["party"]["short"],
                          "votes": integer(estimate["votes"]), "pct": percentage(estimate["pct"])})
    total = sum(row["votes"] for row in model)
    require(not model or len(model) == len({row["candidate"] for row in model}) == 2 and total > 0,
            "invalid ABC modelled pairing")
    for row in model:
        check_share(row["pct"], row["votes"], total, decimals=1)
    return {"as_of": timestamp(result["updated"]).isoformat(), "source": IVANHOE,
            "kind": "modelled_preference_estimate", "status": result["status"],
            "counted_pct": percentage(result["counted"]), "candidates": model}

"""VEC results pages and the dated Ivanhoe preference workbook."""

import re
from io import BytesIO
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile

from .common import (
    Document, Invalid, Observation, candidate, cells, check_share, integer, local_time,
    party, percent, require, unique,
)

BASE = "https://www.vec.vic.gov.au/results/2026-results/"
ASSEMBLY = BASE + "district-election-page"
COUNCIL = BASE + "region-election-page"
IVANHOE = ASSEMBLY + "/results-by-district/Ivanhoe-District-results"
BOOTHS = IVANHOE + "/Ivanhoe-District-results-by-voting-centre"
BOOTH_PARTIES = {"Labor": "labor", "Liberal": "liberal", "Greens": "greens",
                 "Victorian Socialists": "socialists"}


def updated(node):
    matches = re.findall(r"Last updated:\s*(\w+, \d+ \w+ \d{4} \d\d:\d\d:\d\d)", node.text())
    require(matches and len(set(matches)) == 1, "missing or conflicting VEC result timestamps")
    return local_time(matches[0], "%A, %d %B %Y %H:%M:%S")


def labeled(node, *labels):
    values = {}
    for div in node.find("div", **{"class": "main-container"}):
        parts = [item.text() for item in div.children if getattr(item, "tag", None) in {"h2", "p"}]
        if len(parts) == 2 and parts[0] in labels:
            require(parts[0] not in values, f"duplicate VEC label {parts[0]}")
            values[parts[0]] = parts[1]
    return [values[label] for label in labels]


def vote_totals(enrolled, formal, informal, ballots):
    enrolled, formal = integer(enrolled), integer(formal)
    informal_count, informal_pct = informal.split(" (", 1)
    ballot_count, enrollment_pct = ballots.split(" (", 1)
    informal_count, ballot_count = integer(informal_count), integer(ballot_count)
    require(enrolled > 0 and formal + informal_count == ballot_count, "vote totals do not reconcile")
    check_share(informal_pct.split("%")[0], informal_count, ballot_count, 2)
    share = enrollment_pct.split("%")[0]
    check_share(share, ballot_count, enrolled, 2)
    return dict(enrolled=enrolled, formal=formal, informal=informal_count, ballots=ballot_count,
                enrolled_pct=percent(share))


def declarations(body, chamber):
    root = Document(body).root.one("main")
    districts = chamber == "Assembly"
    maximum = 88 if districts else 8
    bar = root.one("div", **{"aria-label": "Declared / Final"})
    declared = integer(bar.attrs["aria-valuenow"])
    require(integer(bar.attrs["aria-valuemax"]) == maximum and declared <= maximum,
            "official declaration total out of range")
    return Observation(updated(root), ASSEMBLY if districts else COUNCIL, {
        "kind": "official_declarations", "declared": declared,
        "denominator": maximum, "final": declared == maximum,
    })


def statewide(body, chamber):
    root = Document(body).root.one("main")
    districts = chamber == "Assembly"
    prefix = "lower" if districts else "upper"
    as_of = updated(root)
    stats = root.one(id=f"{prefix}-house-statistics-panel")
    overall = root.one(id=f"{prefix}-house-overall-panel")
    totals = vote_totals(*labeled(stats, "Total voters enrolled as at close of roll",
                                  "Total formal votes", "Total informal votes", "Total votes counted"))
    overall_text = overall.text()
    recheck = districts and "recheck count progress" in overall_text.casefold()
    final = declarations(body, chamber).data["final"]
    primary_only = "reflect primary figures only" in overall_text.casefold()
    kind = "recheck_progress" if recheck else (
        "final_first_preferences" if final and not primary_only else "provisional_first_preferences"
    )
    rows = []
    for li in overall.one("div", **{"class": "overall-results-table"}).find("li"):
        name, votes, share = cells(li, "p")
        if name == "Party":
            require(votes == "First pref. votes counted", "unexpected VEC party table")
            continue
        votes = integer(votes)
        check_share(share, votes, totals["formal"], 2)
        rows.append((party(name), votes))
    unique((name for name, _ in rows), "VEC party totals")
    counts = dict(rows)
    require(counts.pop("Total") == totals["formal"] and sum(counts.values()) == totals["formal"],
            "party votes do not sum to formal votes")
    return Observation(as_of, ASSEMBLY if districts else COUNCIL, {
        "kind": kind,
        **totals, "party_votes": counts,
    })


def district(body):
    root = Document(body).root.one("main")
    require(root.one("h1").text() == "Ivanhoe District results", "unexpected VEC district")
    as_of = updated(root)
    stats = root.one("div", **{"class": "statistics-container"})
    totals = vote_totals(*labeled(stats, "Total enrolled voters:", "Formal votes:", "Informal votes:",
                                  "Total votes:"))
    table, = (item for item in root.find("table", **{"class": "table-freeze-header-row"})
              if cells(item.one("thead").one("tr"), "th")[:3] == ["Candidate", "Party", "1st pref. votes"])
    rows = []
    for row in table.one("tbody").find("tr"):
        name, affiliation, votes, share = cells(row)
        votes = integer(votes)
        check_share(share, votes, totals["formal"], 2)
        rows.append(dict(candidate=candidate(name), party=party(affiliation), votes=votes,
                         pct=percent(share)))
    unique((r["candidate"] for r in rows), "Ivanhoe candidate names")
    require(len(rows) == 8 and sum(row["votes"] for row in rows) == totals["formal"],
            "Ivanhoe candidates do not reconcile to the formal vote total")
    winner_block = root.one("div", **{"class": "left-column"})
    winner = None
    headings = [i for i in winner_block.children if getattr(i, "tag", None) in {"p", "h3"}]
    for first, second in zip(headings, headings[1:]):
        heading = first.text()
        if first.tag != "h3" or second.tag != "p" or heading not in {"Successful candidate", "Elected member"}:
            continue
        if heading == "Successful candidate" and "provisional results" in winner_block.text().casefold():
            continue
        bold = list(second.find("b")) + list(second.find("strong"))
        text = bold[0].text() if len(bold) == 1 else second.text()
        name = candidate(text) if "," in text else text
        winners = [r["candidate"] for r in rows if r["candidate"].casefold() == name.casefold()]
        if len(winners) == 1:
            winner = winners[0]
    return Observation(as_of, IVANHOE, {
        "kind": "final_first_preferences" if winner else "provisional_first_preferences",
        "final": winner is not None, "declared_candidate": winner, **totals,
        "rows": sorted(rows, key=lambda row: (-row["votes"], row["candidate"])),
    })


def booths(body):
    root = Document(body).root.one("main")
    require(root.one("h1").text() == "Ivanhoe District Results by voting centre", "unexpected booth district")
    table = root.one("table", **{"class": "table-freezeheads-with-zebra-striping"})
    columns = list(table.one("thead").find("th"))
    require([cell.text() for cell in columns[-2:]] == ["Informal votes", "Total votes polled"],
            "unexpected polling centre denominator columns")
    parties = []
    for cell in columns[1:-2]:
        name = cell.one("a").text()
        affiliation = cell.text().removeprefix(name).strip()
        parties.append(party(affiliation))
    require(len(parties) == 8 and all(parties.count(name) == 1 for name in BOOTH_PARTIES),
            "unexpected booth candidate columns")
    lines = [cells(row) for row in table.one("tbody").find("tr")]
    labels = [row[0] for row in lines]
    require(labels.count("Ordinary votes") == labels.count("Ordinary votes total") == 1,
            "missing or duplicate ordinary votes section")
    ordinary = lines[labels.index("Ordinary votes") + 1:labels.index("Ordinary votes total")]
    unique((row[0] for row in ordinary), "ordinary voting centres")
    require(len(ordinary) == 16, "unexpected number of ordinary voting centres")
    published = [integer(v) for v in lines[labels.index("Ordinary votes total")][1:]]
    sums = [0] * (len(parties) + 2)
    rows = []
    for name, *values in ordinary:
        counts = [integer(value) for value in values]
        require(len(counts) == len(sums) and sum(counts[:-1]) == counts[-1],
                f"ordinary booth totals do not reconcile for {name}")
        sums = [a + b for a, b in zip(sums, counts)]
        rows.append(dict(centre=name, formal=sum(counts[:-2]), **{
            BOOTH_PARTIES[p]: votes for p, votes in zip(parties, counts) if p in BOOTH_PARTIES
        }))
    require(sums == published, "ordinary booth rows do not reconcile to published total")
    return Observation(updated(root), BOOTHS, {
        "kind": "ordinary_first_preferences", "rows": sorted(rows, key=lambda row: row["centre"]),
        "formal": sum(sums[:-2]), "informal": sums[-2], "ballots": sums[-1],
    })


def preference_link(body):
    root = Document(body).root.one("main")
    links = [link for link in root.find("a")
             if link.text() in {"3CP results by voting centre", "2CP results by voting centre",
                                "Two candidate preferred results by voting centre"}]
    if not links:
        raise Invalid("no current VEC preference report linked on Ivanhoe results")
    links3 = [link for link in links if link.text().startswith("3CP")]
    link, = links3 or links
    url = urljoin(IVANHOE, link.attrs["href"])
    parsed = urlsplit(url)
    require(parsed.scheme == "https" and parsed.netloc == "www.vec.vic.gov.au",
            "unexpected preference download host")
    require(parsed.path.lower().endswith(".xlsx"),
            "linked preference report has no supported dated workbook format")
    return url, 3 if links3 else 2


def workbook_rows(body):
    with ZipFile(BytesIO(body)) as workbook:
        def xml(path):
            require(workbook.getinfo(path).file_size <= 4 * 1024 * 1024, "workbook entry too large")
            return ElementTree.fromstring(workbook.read(path))

        strings = ["".join(item.itertext()).strip() for item in xml("xl/sharedStrings.xml")]
        require(len(xml("xl/workbook.xml").findall(".//{*}sheet")) == 1,
                "unexpected preference workbook sheets")
        for row in xml("xl/worksheets/sheet1.xml").findall(".//{*}row"):
            values = {}
            for cell in row.findall("{*}c"):
                value = cell.findtext("{*}v")
                if value is not None:
                    col = re.fullmatch(r"([A-Z]+)\d+", cell.attrib["r"])[1]
                    values[col] = strings[int(value)] if cell.get("t") == "s" else value
            yield values


def preference_workbook(body, source, size):
    rows = list(workbook_rows(body))
    label = f"{size}CP"
    require(rows[0]["A"] == {2: "Two Candidate Preferred Summary", 3: "Three Candidate Preferred Summary"}[size]
            and rows[2]["A"] == "State Election 2026"
            and re.fullmatch(r"Ivanhoe District(?: \(Recheck\*\))?", rows[3]["A"]),
            "unexpected preference workbook identity")
    prefix = "Print Date/Time: "
    require(rows[1]["A"].startswith(prefix), "missing preference count timestamp")
    as_of = local_time(rows[1]["A"].removeprefix(prefix), "%d/%m/%Y %I:%M %p")
    columns = "CDE"[:size]
    formal_column, informal_column, ballots_column = "FGH" if size == 3 else "EFG"
    require(rows[4][formal_column] == "Total Formal Votes", "preference denominator column changed")
    index, = [i for i, row in enumerate(rows) if row.get("A") == "TOTAL ALL VOTE TYPES"]
    first, flows, total = rows[index:index + 3]
    require([row["B"] for row in (first, flows, total)] == ["First preferences", "Preference flows", label],
            "unexpected preference totals rows")
    candidates = []
    for col in columns:
        votes, primary, transfers = (integer(row[col]) for row in (total, first, flows))
        require(primary + transfers == votes, "preference transfers do not reconcile")
        candidates.append(dict(candidate=candidate(rows[4][col]), party=party(rows[5][col]),
                               votes=votes, first_preferences=primary, transfers=transfers))
    unique((c["candidate"] for c in candidates), "preference candidates")
    formal, informal, ballots = (integer(total[col]) for col in (formal_column, informal_column, ballots_column))
    require(formal == sum(c["votes"] for c in candidates) and formal + informal == ballots,
            "preference count does not reconcile")
    percentages, = [row for row in rows if row.get("B") == label and row.get(formal_column) == "1"
                    and row is not total]
    for col, person in zip(columns, candidates):
        check_share(float(percentages[col]) * 100, person["votes"], formal, 8)
    return Observation(as_of, source, {
        "kind": f"indicative_{label.lower()}", "formal": formal, "informal": informal,
        "ballots": ballots, "candidates": candidates,
    })

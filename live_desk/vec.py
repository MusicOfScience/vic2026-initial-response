"""VEC public results. Ballot populations and source clocks stay independent."""

import io
import re
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from .common import (Document, Invalid, check_share, integer, local_timestamp, one,
                     percentage, require, share, table_rows)

BASE = "https://www.vec.vic.gov.au/results/2026-results/"
ASSEMBLY = BASE + "district-election-page"
COUNCIL = BASE + "region-election-page"
IVANHOE = ASSEMBLY + "/results-by-district/Ivanhoe-District-results"
BOOTHS = IVANHOE + "/Ivanhoe-District-results-by-voting-centre"

PARTIES = {
    "": "Independent", "Australian Labor Party": "Labor", "The Greens": "Greens",
    "Australian Labor Party - Victorian Branch": "Labor",
    "One Nation Victoria": "One Nation", "The Nationals": "Coalition",
    "Liberal / The Nationals": "Coalition", "Liberal": "Coalition",
}
BOOTH_KEYS = {"Labor": "labor", "Liberal": "liberal", "Greens": "greens",
              "Victorian Socialists": "socialists"}
DISPLAY_PARTIES = ("Coalition", "Labor", "Greens", "One Nation", "Victorian Socialists")


def source_time(node):
    dates = set(re.findall(r"Last updated:\s*([A-Za-z]+, \d{1,2} [A-Za-z]+ \d{4} \d{2}:\d{2}:\d{2})",
                           node.text()))
    return local_timestamp(one(dates), "%A, %d %B %Y %H:%M:%S").isoformat()


def stats(node, labels):
    fields = {}
    for field, label in zip(("enrolled", "formal", "informal", "ballots"), labels, strict=True):
        for row in node.find("div", css="main-container"):
            parts = [child.text() for child in row.parts if hasattr(child, "tag")]
            if len(parts) == 2 and parts[0].removesuffix(":") == label:
                require(field not in fields, f"duplicate {label}")
                match = re.fullmatch(r"([\d,]+)(?: \(([\d.]+)% .*\))?", parts[1])
                require(match, f"invalid {label}")
                fields[field] = integer(match[1])
                if field in {"informal", "ballots"}:
                    fields[field + "_reported_pct"] = percentage(match[2]) if match[2] else None
    require(len(fields) == 6, "incomplete ballot statistics")
    e, f, i, b = (fields[k] for k in ("enrolled", "formal", "informal", "ballots"))
    require(e > 0 and f + i == b <= e, "ballot totals do not reconcile to enrolment")
    for field, numerator, denominator in (("informal", i, b), ("ballots", b, e)):
        reported = fields.pop(field + "_reported_pct")
        require(reported is not None or b == 0, f"missing {field} percentage")
        if reported is not None:
            check_share(reported, numerator, denominator)
    return {**fields, "enrolled_pct": round(share(b, e), 2)}


def statewide(body, chamber):
    page = Document(body).root
    house, total, url = ("lower", 88, ASSEMBLY) if chamber == "Assembly" else ("upper", 8, COUNCIL)
    heading = "District results" if chamber == "Assembly" else "Region results"
    require(one(page.find("h1")).text() == heading, "unexpected VEC chamber")
    overall = one(page.find(id=f"{house}-house-overall-panel"))
    stat_panel = one(page.find(id=f"{house}-house-statistics-panel"))
    as_of = source_time(page)
    counter = one(page.find(role="progressbar", **{"aria-label": "Declared / Final"}))
    declared = integer(counter.attrs["aria-valuenow"])
    require(integer(counter.attrs["aria-valuemax"]) == total and declared <= total,
            "unexpected number of VEC contests")
    ballots = stats(stat_panel, ("Total voters enrolled as at close of roll", "Total formal votes",
                                 "Total informal votes", "Total votes counted"))
    table = one(overall.find(css="overall-results-table"))
    rows = [[p.text() for p in row.find("p")] for row in table.find(css="main-container")]
    require(rows[0] == ["Party", "First pref. votes counted", "% First pref. votes counted"]
            and rows[1][0] == "Total", "unexpected statewide table headings")
    formal = ballots["formal"]
    require(integer(rows[1][1]) == formal, "statewide totals disagree")
    if formal:
        check_share(rows[1][2], formal, formal)
    data = {}
    for name, votes, pct in rows[2:]:
        require(name and name not in data, "missing or duplicate party")
        data[name] = integer(votes)
        check_share(pct, data[name], formal)
    require(data and sum(data.values()) == formal, "party votes do not reconcile to formal")
    phase = "final" if declared == total else (
        "recheck" if "reflect the recheck count progress" in overall.text() else "primary"
    )
    require(phase != "final" or formal > 0, "final chamber has no formal votes")
    return {"as_of": as_of, "source": url, "phase": phase, "declared": declared,
            "contests": total, "ballots": ballots, "votes": data}


def candidate(raw):
    surname, given = raw.split(", ", 1)
    require(surname and given, "missing candidate name")
    return f"{given} {surname.title()}"


def local_party(raw):
    return raw if raw == "Liberal" else PARTIES.get(raw, raw)


def ivanhoe(body):
    page = Document(body).root
    require(one(page.find("h1")).text() == "Ivanhoe District results", "wrong district")
    as_of = source_time(page)
    stat_panel = one(page.find(css="statistics-container"))
    ballots = ivanhoe_stats(stat_panel)
    table = result_table(page, "first-preference")
    header, *results = [[cell.text() for cell in row] for row in table_rows(table)]
    require(header == ["Candidate", "Party", "1st pref. votes", "% votes"], "unexpected primary headings")
    entries = []
    for name, party, votes, pct in results:
        votes = integer(votes)
        check_share(pct, votes, ballots["formal"])
        entries.append({"candidate": candidate(name), "party": local_party(party),
                        "votes": votes, "pct": percentage(pct)})
    require(entries and len({row["candidate"] for row in entries}) == len(entries)
            and sum(row["votes"] for row in entries) == ballots["formal"], "invalid Ivanhoe primary total")
    summaries = [node.text() for node in page.find("h2", **{"data-results-section": "results-summary"})]
    final_label = any(label.casefold() in {"final results", "declared results"} for label in summaries)
    winner_panel = one(page.find(css="left-column"))
    final_label = final_label or any(h.text() == "Elected member" for h in winner_panel.find("h3"))
    winners = [row["candidate"] for row in entries if row["candidate"].casefold() in winner_panel.text().casefold()
               or any(raw.casefold() in winner_panel.text().casefold()
                      for raw, *_ in results if candidate(raw) == row["candidate"])]
    require(not final_label or len(winners) == 1 and ballots["formal"] > 0,
            "final Ivanhoe result lacks an identifiable successful candidate")
    links = [a.attrs["href"] for a in page.find("a") if a.text() == "3CP results by voting centre"]
    return {"as_of": as_of, "source": IVANHOE, "ballots": ballots,
            "phase": "final" if final_label else "mixed" if "mix of primary and rechecked" in page.text() else "primary",
            "winner": winners[0] if final_label else None,
            "rows": sorted(entries, key=lambda row: (-row["votes"], row["candidate"]))}, links


def ivanhoe_stats(stat_panel):
    labels = {p.text().removesuffix(":") for p in stat_panel.find("p", css="list-item-title")}
    enrolment = "Total enrolled voters" if "Total enrolled voters" in labels else "Total enrolment as at close of rolls"
    return stats(stat_panel, (enrolment, "Formal votes", "Informal votes", "Total votes"))


def result_table(page, section):
    containers = []
    for node in page.find("div"):
        direct = [child for child in node.parts if hasattr(child, "tag")]
        if any(child.attrs.get("data-results-section") == section for child in direct):
            tables = list(node.find("table"))
            if tables:
                containers.extend(tables)
    return one(containers)


def preference_count(body, primary):
    page = Document(body).root
    if primary["phase"] == "final":
        section = "distribution-of-preferences"
        headings = ["Candidate", "Party", "Votes after distribution", "% votes"]
        kind = "final_distribution"
    else:
        section = "two-candidate-pref-results"
        headings = ["Party", "Candidate", "Preferred votes", "% preferred votes"]
        kind = "indicative_2cp"
    if not list(page.find(**{"data-results-section": section})):
        return None
    header, *rows = [[cell.text() for cell in row]
                     for row in table_rows(result_table(page, section))]
    require(header == headings and len(rows) == 2, "unexpected preference table")
    if kind == "indicative_2cp":
        rows = [[name, party, votes, pct] for party, name, votes, pct in rows]
    formal = sum(integer(row[2]) for row in rows)
    known = {row["candidate"]: row["party"] for row in primary["rows"]}
    candidates = []
    for raw, party, votes, pct in rows:
        name = candidate(raw)
        votes = integer(votes)
        require(known.get(name) == local_party(party), "preference candidate absent from district field")
        check_share(pct, votes, formal)
        candidates.append({"candidate": name, "party": known[name], "votes": votes})
    require(formal > 0 and len({row["candidate"] for row in candidates}) == 2, "empty or duplicate 2CP")
    if kind == "final_distribution":
        winner = max(candidates, key=lambda row: row["votes"])
        require(formal == primary["ballots"]["formal"] and winner["candidate"] == primary["winner"]
                and 2 * winner["votes"] > formal, "distribution does not reconcile to the declaration")
    return {"as_of": primary["as_of"], "source": IVANHOE, "kind": kind,
            "formal": formal, "candidates": candidates}


def booths(body):
    page = Document(body).root
    require(one(page.find("h1")).text() == "Ivanhoe District Results by voting centre", "wrong booth page")
    as_of = source_time(page)
    table = one(page.find("table", css="table-freezeheads-with-zebra-striping"))
    header, *raw_rows = table_rows(table)
    header = [cell.text() for cell in header]
    require(header[0] == "" and header[-2:] == ["Informal votes", "Total votes polled"],
            "unexpected booth headings")
    positions = {}
    for position, name in enumerate(header[1:-2], 1):
        for source_name, label in PARTIES.items():
            party = local_party(source_name)
            if source_name and party in BOOTH_KEYS and name.endswith(" " + source_name):
                require(BOOTH_KEYS[party] not in positions, "duplicate booth party")
                positions[BOOTH_KEYS[party]] = position - 1
        if name.endswith(" Victorian Socialists"):
            require("socialists" not in positions, "duplicate booth party")
            positions["socialists"] = position - 1
    require(set(positions) == set(BOOTH_KEYS.values()), "missing booth parties")
    rows = [[cell.text() for cell in row] for row in raw_rows]
    names = [row[0] for row in rows]
    require(names.count("Ordinary votes") == names.count("Ordinary votes total") == 1,
            "ordinary booth section missing or duplicated")
    start, end = names.index("Ordinary votes"), names.index("Ordinary votes total")
    block = rows[start + 1:end]
    require(block and len({row[0].casefold() for row in block}) == len(block), "duplicate or missing voting centres")

    def counts(row):
        require(len(row) == len(header) and row[0], "malformed voting-centre row")
        nums = [integer(value) for value in row[1:]]
        require(sum(nums[:-1]) == nums[-1], f"{row[0]}: booth totals disagree")
        return nums

    ordinary = [counts(row) for row in block]
    total = counts(rows[end])
    require([sum(values) for values in zip(*ordinary, strict=True)] == total,
            "ordinary booths disagree with aggregate")
    district = ivanhoe_stats(one(page.find(css="statistics-container")))
    require(names.count("Total first preference votes") == 1, "district booth aggregate missing")
    aggregate = counts(rows[names.index("Total first preference votes")])
    require(aggregate[-1] == district["ballots"] and aggregate[-2] == district["informal"]
            and all(o <= a for o, a in zip(total, aggregate, strict=True)),
            "ordinary and district aggregates disagree")
    projected = [{"centre": row[0], "formal": sum(nums[:-2]),
                  **{key: nums[position] for key, position in positions.items()}}
                 for row, nums in zip(block, ordinary, strict=True)]
    return {"as_of": as_of, "source": BOOTHS, "ordinary_ballots": total[-1],
            "ordinary_formal": total[-1] - total[-2], "rows": projected}


def workbook_url(path):
    url = urljoin(IVANHOE, path)
    parsed = urlparse(url)
    require(parsed.scheme == "https" and parsed.netloc == "www.vec.vic.gov.au"
            and parsed.path.startswith("/-/media/") and parsed.path.endswith(".xlsx"),
            "unexpected 3CP workbook URL")
    return url


def three_cp(body, url):
    try:
        with ZipFile(io.BytesIO(body)) as book:
            def xml(name):
                require(book.getinfo(name).file_size <= 1_000_000, "oversized workbook member")
                return ElementTree.fromstring(book.read(name))
            strings = ["".join(n.text or "" for n in item.findall(".//{*}t"))
                       for item in xml("xl/sharedStrings.xml")]
            sheet = {}
            for cell in xml("xl/worksheets/sheet1.xml").findall(".//{*}c"):
                value = cell.findtext("{*}v")
                if value is not None:
                    address = cell.attrib["r"]
                    require(address not in sheet, "duplicate workbook cell")
                    sheet[address] = strings[integer(value)] if cell.get("t") == "s" else value
    except (BadZipFile, ElementTree.ParseError) as exc:
        raise Invalid("invalid VEC workbook") from exc

    require(sheet["A1"] == "Three Candidate Preferred Summary" and sheet["A3"] == "State Election 2026"
            and sheet["A4"].startswith("Ivanhoe District") and sheet["F5"] == "Total Formal Votes",
            "unexpected 3CP workbook")
    as_of = local_timestamp(sheet["A2"], "Print Date/Time: %d/%m/%Y %I:%M %p").isoformat()
    first = integer(one(address[1:] for address, value in sheet.items()
                        if address.startswith("A") and value == "TOTAL ALL VOTE TYPES"))
    labels = [sheet[f"B{first + offset}"] for offset in range(3)]
    require(labels == ["First preferences", "Preference flows", "3CP"], "unexpected 3CP totals block")
    columns = "CDE"
    totals = [[integer(sheet[f"{c}{first + offset}"]) for c in "CDEF"] for offset in range(3)]
    require(all(sum(row[:3]) == row[3] for row in totals)
            and all(a + b == c for a, b, c in zip(*totals, strict=True)), "3CP totals disagree")
    require(totals[2][3] > 0, "3CP workbook has no formal votes")
    candidates = [
        {"candidate": candidate(sheet[f"{c}5"]), "party": local_party(sheet[f"{c}6"]),
         "votes": totals[2][n], "first_preferences": totals[0][n], "transfers": totals[1][n]}
        for n, c in enumerate(columns)
    ]
    require(len({row["candidate"] for row in candidates}) == 3, "duplicate 3CP candidate")
    return {"as_of": as_of, "source": url, "kind": "indicative_3cp",
            "formal": totals[2][3], "candidates": candidates}

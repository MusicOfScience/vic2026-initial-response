"""Review independent observations and project them into the existing site feeds."""

import argparse
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from . import abc, vec
from .common import (
    ELECTION_DAY, MELBOURNE, Invalid, NetworkFailure, display_time, fetch, log, require, stamp,
)

FILES = ("latest.json", "ivanhoe-latest.json", "election-snapshots.json")
DB = FILES[2]

CHAMBER_SECTIONS = {
    "abc_assembly": "Assembly — ABC calls",
    "vec_assembly_primary": "Assembly — VEC provisional first preferences",
    "vec_council_primary": "Council — VEC provisional first preferences",
    "abc_council": "Council — ABC won or likely",
}
DISTRICT_SECTIONS = {"vec_ivanhoe_primary": "primary", "vec_ivanhoe_booths": "booths"}
LABELS = {
    "abc_assembly": "ABC Assembly", "abc_council": "ABC Council",
    "vec_assembly_primary": "VEC Assembly first preferences", "vec_assembly_recheck": "VEC Assembly recheck",
    "vec_council_primary": "VEC Council first preferences", "vec_ivanhoe_primary": "VEC Ivanhoe first preferences",
    "vec_ivanhoe_booths": "VEC ordinary centres", "vec_ivanhoe_3cp": "VEC indicative 3CP",
    "vec_ivanhoe_2cp": "VEC indicative 2CP", "abc_ivanhoe": "ABC Ivanhoe estimate",
    "vec_assembly_declarations": "VEC Assembly declarations", "vec_council_declarations": "VEC Council declarations",
}
PARTIES = ("Coalition", "Labor", "Greens", "One Nation", "Victorian Socialists")
REASONS = {
    "updated": "updated", "unchanged": "unchanged; prior observation retained",
    "stale_data": "older cached data; prior observation retained",
    "validation_failure": "validation failed; prior observation retained where available",
    "network_failure": "retrieval failed; prior observation retained where available",
    "unavailable": "no comparable observation; prior observation retained where available",
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_inputs(directory):
    state = read(directory / FILES[0])
    district = read(directory / FILES[1])
    snapshots = read(directory / DB) if (directory / DB).exists() else {
        "schema": 1, "sections": {}, "reviews": {},
    }
    validate_feeds(state, district)
    require(snapshots["schema"] == 1 and isinstance(snapshots["sections"], dict)
            and isinstance(snapshots["reviews"], dict), "invalid observation store")
    for record in snapshots["sections"].values():
        require(stamp(record["as_of"]) <= stamp(record["source_watermark"])
                and isinstance(record["data"], dict), "invalid retained observation")
    return state, district, snapshots


def chamber_title(title):
    # The public live desk used this label during the Assembly recheck phase.
    # Normalize section identity only; the retained title and observation stay intact.
    if title == "Assembly — VEC rechecked first preferences":
        return "Assembly — VEC provisional first preferences"
    return title.replace(" — VEC final first preferences", " — VEC provisional first preferences")


def validate_feeds(state, district):
    require(type(state["schema"]) is int and state["schema"] == 1
            and isinstance(state["stories"], list) and isinstance(state["status"], str)
            and isinstance(state["chambers"], list), "invalid statewide feed")
    for key, title in CHAMBER_SECTIONS.items():
        matching = [row for row in state["chambers"] if chamber_title(row["title"]) == title]
        require(len(matching) == 1 and isinstance(matching[0]["rows"], list),
                f"missing or duplicate statewide section: {title}")
        if key.startswith("abc"):
            seats = [row["seats"] for row in matching[0]["rows"]]
            require(all(type(seat) is int and seat >= 0 for seat in seats)
                    and sum(seats) == (88 if key == "abc_assembly" else 40), f"invalid seats: {title}")
    require(type(district["schema"]) is int and district["schema"] == 1
            and district["district"] == "Ivanhoe" and isinstance(district["assessment"], dict)
            and isinstance(district["status"], str) and isinstance(district["status_note"], str)
            and isinstance(district["primary"]["rows"], list)
            and isinstance(district["booths"]["rows"], list)
            and len(district["tcp"]["candidates"]) == 2, "invalid Ivanhoe feed")
    for feed in (state, district):
        stamp(feed["reviewed_at"])


def legacy_floor(section):
    if section is None:
        return ELECTION_DAY
    if isinstance(section["source"], dict) and "as_of" in section["source"]:
        return stamp(section["source"]["as_of"])
    if isinstance(section["source"], dict):
        # Only the historical Assembly primary lacks an ISO timestamp.
        date, time, _ = re.fullmatch(r"(\d+ \w+), (\d\d:\d\d:\d\d) (AED[ST])",
                                        section["as_of"]).groups()
        return datetime.strptime(f"{date} 2026 {time}", "%d %B %Y %H:%M:%S").replace(
            tzinfo=MELBOURNE,
        )
    return stamp(section["as_of"])


def chamber_update(target, observation):
    data = observation.data
    if data["kind"].startswith("media_"):
        seats = {row["party"]: row["won"] + row["likely"] for row in data["rows"]}
        parties = [row["party"] for row in target["rows"] if row["party"] != "Unallocated"]
        parties += [name for name in seats if seats[name] and name not in parties]
        rows = [dict(party=name, seats=seats.get(name, 0)) for name in parties]
        rows.append(dict(party="Unallocated", seats=data["unallocated"]))
        note = f"ABC reports {data['counted_pct']:g}% counted. Media allocations."
        if data["kind"] == "media_won_or_likely":
            split = "; ".join(f"{r['party']} {r['won']} won + {r['likely']} likely"
                              for r in data["rows"] if r["won"] or r["likely"])
            note += f" {split}."
    else:
        counts = dict(data["party_votes"])
        counts["Coalition"] = sum(counts.get(name, 0) for name in ("Coalition", "Liberal", "The Nationals"))
        formal = data["formal"]
        rows = [dict(party=name, vote=round(100 * counts.get(name, 0) / formal, 2) if formal else 0)
                for name in PARTIES]
        stage = "Final published first preferences" if data["kind"] == "final_first_preferences" else "Provisional"
        note = (f"{stage}. {data['ballots']:,} ballots, {data['enrolled_pct']:g}% of enrolment. "
                f"{formal:,} formal and {data['informal']:,} informal. Selected parties’ shares of formal votes.")
    title = chamber_title(target["title"])
    if data["kind"] == "final_first_preferences":
        title = title.replace("provisional first preferences", "final first preferences")
    return dict(title=title, as_of=display_time(observation.as_of), rows=rows, note=note,
                source=dict(**{k: v for k, v in target["source"].items() if k not in {"url", "as_of"}},
                            url=observation.source, as_of=observation.as_of.isoformat()))


def district_update(key, observation):
    data = observation.data
    result = dict(as_of=observation.as_of.isoformat(), source=observation.source, rows=data["rows"])
    if key == "booths":
        result["note"] = (f"{len(data['rows'])} ordinary centres; {data['formal']:,} formal and "
                          f"{data['informal']:,} informal. Reconciled with the published ordinary total.")
    else:
        result.update(ballots=data["ballots"], enrolled_pct=data["enrolled_pct"])
        stage = "Provisional first preferences."
        if data["final"]:
            stage = f"Declared successful candidate: {data['declared_candidate']}."
        result["note"] = (f"{stage} {data['formal']:,} formal plus {data['informal']:,} informal; "
                          f"{data['enrolled']:,} enrolled.")
    return result


def legacy_unchanged(old, new, data):
    if not old or old["rows"] != new["rows"] or old.get("title") != new.get("title"):
        return False
    if "ballots" in new:
        return (old["ballots"] == new["ballots"] and old["enrolled_pct"] == new["enrolled_pct"]
                and f"{data['formal']:,} formal" in old["note"]
                and f"{data['informal']:,} informal" in old["note"])
    if data["kind"] == "ordinary_first_preferences":
        return f"{data['formal']:,} formal" in old["note"] and f"{data['informal']:,} informal" in old["note"]
    if data["kind"] == "media_calls":
        return f"{data['counted_pct']:g}% counted" in old["note"]
    if data["kind"] == "media_won_or_likely":
        if f"{data['counted_pct']:g}% counted" not in old["note"]:
            return False
        for row in data["rows"]:
            if row["likely"]:
                pattern = rf"{re.escape(row['party'])} {row['won']}(?: won)? \+ {row['likely']}\b"
                if not re.search(pattern, old["note"]):
                    return False
        # Require all formerly described likely seats to be accounted for.
        return sum(row["likely"] for row in data["rows"]) == sum(
            int(value) for value in re.findall(r"\+ (\d+)\b", old["note"])
        )
    return f"{data['formal']:,} formal" in old["note"] and f"{data['informal']:,} informal" in old["note"]


def final_confirmed(store):
    sections = store["sections"]
    return all(sections.get(key, {}).get("data", {}).get("final") is True for key in (
        "vec_assembly_declarations", "vec_council_declarations", "vec_ivanhoe_primary",
    ))


def collect(state, district, store, get=fetch, clock=lambda: datetime.now(MELBOURNE)):
    sections = store["sections"]
    reviews = {}
    cache = {}

    def download(url):
        if url not in cache:
            try:
                cache[url] = get(url)
            except (NetworkFailure, Invalid) as exc:
                cache[url] = exc
        if isinstance(cache[url], Exception):
            raise cache[url]
        return cache[url]

    def outcome(key, status, reason, observation=None):
        reviews[key] = {"status": status, "reason": reason}
        if observation:
            reviews[key]["source"] = observation.source
            reviews[key]["source_as_of"] = observation.as_of.isoformat()
        log("source_review", section=key, **reviews[key])

    def accept(key, obs):
        require(ELECTION_DAY <= obs.as_of <= clock(), "observation outside election/review dates")
        previous = sections.get(key)
        target = projection = index = district_key = None
        if key in CHAMBER_SECTIONS:
            index = next(i for i, value in enumerate(state["chambers"]) if chamber_title(value["title"]) == CHAMBER_SECTIONS[key])
            target = state["chambers"][index]
            projection = chamber_update(target, obs)
        if key in DISTRICT_SECTIONS:
            district_key = DISTRICT_SECTIONS[key]
            target = district[district_key]
            projection = district_update(district_key, obs)
        # Honour the currently committed feed even if it was also edited by an editor.
        floor = legacy_floor(target)
        if key == "vec_ivanhoe_2cp":
            floor = legacy_floor(district["tcp"])
        if key == "abc_ivanhoe":
            floor = stamp("2026-12-02T18:17:00+11:00")
        if previous:
            floor = max(floor, stamp(previous["source_watermark"]))
        other_phase = {"vec_assembly_primary": "vec_assembly_recheck",
                       "vec_assembly_recheck": "vec_assembly_primary"}.get(key)
        if other_phase in sections:
            floor = max(floor, stamp(sections[other_phase]["source_watermark"]))

        if obs.as_of < floor:
            outcome(key, "stale_data", f"source timestamp predates {floor.isoformat()}", obs)
            return
        # The public feed may have been advanced by an independent publisher.
        # Never compare an observation at its newer timestamp only to an older
        # store record, and never ignore a genuine same-vintage disagreement.
        target_is_newer = target is not None and (
            previous is None or legacy_floor(target) > stamp(previous["source_watermark"])
        )
        same = (legacy_unchanged(target, projection, obs.data) if target_is_newer
                else previous is not None and previous["data"] == obs.data)
        if obs.as_of == floor and not same:
            raise Invalid("different values at the already published source timestamp")
        if obs.data.get("ballots") == 0 and (previous or target):
            known = previous and previous["data"].get("ballots", 0) > 0
            if known or (target and any(r.get("votes", r.get("vote", 0)) for r in target["rows"])):
                raise Invalid("zero result would replace a counted result")
        published_at = ((legacy_floor(target).isoformat() if target_is_newer else previous["as_of"])
                        if same else obs.as_of.isoformat())
        sections[key] = dict(as_of=published_at, source_watermark=obs.as_of.isoformat(),
                             source=obs.source, data=obs.data)
        if same:
            outcome(key, "unchanged", "same observation; original observation time retained", obs)
            return
        if index is not None:
            state["chambers"][index] = projection
        if district_key:
            district[district_key] = projection
        if key == "vec_ivanhoe_2cp":
            pair = [{k: row[k] for k in ("candidate", "party", "votes")} for row in obs.data["candidates"]]
            district["tcp"] = dict(as_of=obs.as_of.isoformat(), source=obs.source, candidates=pair,
                                   missing_formal=None, missing_label=None,
                                   reference_pct_second=None,
                                   note="VEC indicative pairing. Results may change during counting.")
        outcome(key, "updated", "newer validated observation", obs)

    def poll(key, parser, url, *args):
        try:
            accept(key, parser(download(url), *args))
        except NetworkFailure as exc:
            outcome(key, "network_failure", str(exc))
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, BadZipFile, ParseError) as exc:
            outcome(key, "validation_failure", str(exc))

    poll("abc_assembly", abc.assembly, abc.ASSEMBLY)
    poll("abc_council", abc.council, abc.COUNCIL)
    for name, url in (("Assembly", vec.ASSEMBLY), ("Council", vec.COUNCIL)):
        prefix = "vec_" + name.lower()
        poll(prefix + "_declarations", vec.declarations, url, name)
        key = prefix + "_primary"
        try:
            observation = vec.statewide(download(url), name)
            if observation.data["kind"] == "recheck_progress":
                outcome(key, "unavailable", "VEC supplies a recheck-only ballot population", observation)
                key = prefix + "_recheck"
            accept(key, observation)
        except NetworkFailure as exc:
            outcome(key, "network_failure", str(exc))
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            outcome(key, "validation_failure", str(exc))

    poll("vec_ivanhoe_primary", vec.district, vec.IVANHOE)
    poll("vec_ivanhoe_booths", vec.booths, vec.BOOTHS)
    poll("abc_ivanhoe", abc.ivanhoe, abc.IVANHOE)
    try:
        url, size = vec.preference_link(download(vec.IVANHOE))
    except NetworkFailure as exc:
        outcome("vec_ivanhoe_preferences", "network_failure", str(exc))
    except (ValueError, KeyError, TypeError) as exc:
        outcome("vec_ivanhoe_preferences", "validation_failure", str(exc))
    else:
        poll(f"vec_ivanhoe_{size}cp", lambda body: vec.preference_workbook(body, url, size), url)

    def summarize(keys):
        items = []
        for key in keys:
            label = LABELS.get(key, "VEC preference report")
            if key.endswith("_declarations") and key in sections:
                data = sections[key]["data"]
                label += f" ({data['declared']}/{data['denominator']})"
            items.append(f"{label} {REASONS[reviews[key]['status']]}")
        return ". ".join(items) + "."

    reviewed_at = clock().isoformat(timespec="seconds")
    require(stamp(reviewed_at) >= max(stamp(state["reviewed_at"]), stamp(district["reviewed_at"])),
            "review clock predates current publication")
    complete = final_confirmed(store)
    state_status = summarize(k for k in reviews if "ivanhoe" not in k)
    if complete:
        state_status = "Official results confirmed for both chambers and Ivanhoe. " + state_status
    state.update(reviewed_at=reviewed_at, status=state_status)
    district_keys = [k for k in reviews if "ivanhoe" in k]
    district_status = "partial" if any(reviews[k]["status"] == "updated" for k in district_keys) else "retained"
    district.update(reviewed_at=reviewed_at, status="final" if complete else district_status,
                    status_note=summarize(district_keys))
    store.update(reviewed_at=reviewed_at, reviews=reviews, final_confirmed=complete)
    validate_feeds(state, district)


def write_outputs(directory, values):
    directory.mkdir(parents=True, exist_ok=True)
    staged = []
    try:
        for name, value in zip(FILES, values):
            with tempfile.NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8", delete=False) as file:
                path = Path(file.name)
                staged.append((path, directory / name))
                json.dump(value, file, ensure_ascii=False, indent=2, allow_nan=False)
                file.write("\n")
                file.flush()
                os.fchmod(file.fileno(), 0o644)
                os.fsync(file.fileno())
        for path, dest in staged:
            os.replace(path, dest)
            require(read(dest) == values[FILES.index(dest.name)], f"read-back mismatch for {dest.name}")
    finally:
        for path, _ in staged:
            path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path, default=Path("."))
    parser.add_argument("--scheduled", action="store_true")
    args = parser.parse_args()
    try:
        values = read_inputs(args.input)
        if args.scheduled:
            if final_confirmed(values[2]):
                log("review_skipped", reason="all official results confirmed")
                return
            if not 8 <= datetime.now(MELBOURNE).hour <= 22:
                log("review_skipped", reason="outside Melbourne counting hours")
                return
        collect(*values)
        write_outputs(args.output, values)
        log("files_verified", files=FILES, reviewed_at=values[2]["reviewed_at"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log("publication_failure", reason=str(exc))
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()

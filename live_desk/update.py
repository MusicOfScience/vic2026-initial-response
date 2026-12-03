"""Review the two public feeds and the machine-readable analytical snapshot."""

import argparse
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from . import abc, vec
from .common import (MELBOURNE, Document, Invalid, NetworkError, emit, fetch, local_timestamp,
                     one, require, share, timestamp)

STATE = "live-snapshots.json"
FILES = ("latest.json", "ivanhoe-latest.json", STATE)
CHAMBERS = ("Assembly", "Council")


@dataclass(frozen=True)
class Section:
    key: str
    label: str
    load: object


def load_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=f".{path.name}.", delete=False) as file:
        tmp = Path(file.name)
        try:
            json.dump(value, file, ensure_ascii=False, allow_nan=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def source_ref(observation, label):
    return {"label": label, "url": observation["source"], "as_of": observation["as_of"]}


def observation_label(value):
    t = timestamp(value)
    return f"{t.day} {t:%B, %H:%M:%S %Z}"


def legacy_time(panel):
    source = panel["source"]
    if "as_of" in source:
        return source["as_of"]
    # The original panel predates ISO source timestamps.
    return local_timestamp(panel["as_of"].split(" AEDT")[0] + " 2026",
                           "%d %B, %H:%M:%S %Y").isoformat()


def chamber_rows(snapshot):
    data = {}
    for name, votes in snapshot["votes"].items():
        party = vec.PARTIES.get(name, name)
        data[party] = data.get(party, 0) + votes
    return [{"party": name, "vote": round(share(data.get(name, 0), snapshot["ballots"]["formal"]), 2)}
            for name in vec.DISPLAY_PARTIES]


def seat_rows(snapshot):
    names = dict.fromkeys([*vec.DISPLAY_PARTIES, *snapshot["won"], *snapshot["likely"]])
    rows = [{"party": name, "seats": count} for name in names
            if (count := snapshot["won"].get(name, 0) + snapshot["likely"].get(name, 0))]
    return rows + [{"party": "Unallocated", "seats": snapshot["unallocated"]}]


def vec_panel(chamber, observation):
    phase = observation["phase"]
    title = {
        "recheck": f"{chamber} — VEC recheck progress",
        "primary": f"{chamber} — VEC provisional first preferences",
        "final": f"{chamber} — VEC final first preferences",
    }[phase]
    b = observation["ballots"]
    population = {
        "recheck": "Recheck population only. Earlier cumulative first preferences are shown separately.",
        "primary": "Provisional statewide first preferences.",
        "final": "Final statewide first preferences.",
    }[phase]
    return {"title": title, "as_of": observation_label(observation["as_of"]),
            "rows": chamber_rows(observation),
            "note": f"{b['ballots']:,} ballots, {b['enrolled_pct']:.2f}% of enrolment. "
                    f"{b['formal']:,} formal and {b['informal']:,} informal. "
                    f"{observation['declared']}/{observation['contests']} contests declared/final. "
                    f"{population} Selected party shares use formal votes in this count.",
            "source": source_ref(observation, "VEC district count" if chamber == "Assembly" else "VEC region count")}


def abc_panel(chamber, observation):
    likely = observation["likely"]
    breakdown = "; ".join(f"{party} {won} won + {likely.get(party, 0)} likely"
                          for party, won in observation["won"].items()
                          if won or likely.get(party, 0))
    note = f"ABC reports {observation['counted_pct']:.1f}% counted. Media allocations separate from VEC declarations."
    if likely:
        note += " " + breakdown + "."
    return {"title": f"{chamber} — ABC " + ("calls" if chamber == "Assembly" else "won or likely"),
            "as_of": observation_label(observation["as_of"]), "rows": seat_rows(observation),
            "note": note, "source": source_ref(observation, "ABC party totals" if chamber == "Assembly" else "ABC Council")}


def legacy_match(key, observation, old):
    """Compare the values available in a pre-pipeline feed without inferring missing fields."""
    if key.startswith("abc_") and key != "abc_ivanhoe":
        old_seats = {row["party"]: row["seats"] for row in old["rows"] if row["seats"]}
        new_seats = {row["party"]: row["seats"] for row in seat_rows(observation) if row["seats"]}
        counted = re.search(r"ABC ([\d.]+)% counted", old["note"])
        if key == "abc_council":
            # The legacy note's free-form split cannot establish equality by itself.
            for name in observation["won"]:
                won = observation["won"][name]
                likely = observation["likely"].get(name, 0)
                pattern = rf"{re.escape(name)} {won}(?: won)?"
                if likely:
                    pattern += rf" \+ {likely}"
                if won + likely and not re.search(pattern + r"(?=[.;]|$)", old["note"]):
                    return False
        return old_seats == new_seats and counted and float(counted[1]) == observation["counted_pct"]
    if key.startswith("vec_"):
        ballots = observation["ballots"]
        return old["rows"] == chamber_rows(observation) and (
            f"{ballots['formal']:,} formal" in old["note"] and f"{ballots['informal']:,} informal" in old["note"]
        )
    if key == "ivanhoe_primary":
        ballots = observation["ballots"]
        return (old["rows"] == observation["rows"] and old["ballots"] == ballots["ballots"]
                and old["enrolled_pct"] == ballots["enrolled_pct"] and observation["winner"] is None)
    if key == "ivanhoe_booths":
        return {row["centre"]: row for row in old["rows"]} == {
            row["centre"]: row for row in observation["rows"]
        }
    return False


def check_output(statewide, district):
    require(type(statewide["schema"]) is int and statewide["schema"] == 1
            and type(district["schema"]) is int and district["schema"] == 1
            and district["district"] == "Ivanhoe", "invalid public schemas")
    require(isinstance(statewide["stories"], list) and isinstance(district["assessment"], dict),
            "editorial fields are missing")
    for feed in (statewide, district):
        timestamp(feed["reviewed_at"])
    for chamber, size in zip(CHAMBERS, (88, 40), strict=True):
        panel = one(c for c in statewide["chambers"] if c["title"].startswith(f"{chamber} — ABC "))
        require(sum(row["seats"] for row in panel["rows"]) == size
                and all(type(row["seats"]) is int and row["seats"] >= 0 for row in panel["rows"]),
                f"{chamber} allocation does not reconcile to {size}")
    for key in ("primary", "booths", "tcp"):
        timestamp(district[key]["as_of"])
        require(isinstance(district[key]["source"], str), f"Ivanhoe {key} source missing")
    require(len(district["tcp"]["candidates"]) in (2, 3), "invalid Ivanhoe preference count shape")


def is_final(state):
    snapshots = state["observations"]
    seen = state["last_seen"]
    return all(snapshots.get(key, {}).get("phase") == "final"
               for key in ("vec_assembly", "vec_council", "ivanhoe_primary")) and (
        snapshots.get("ivanhoe_preference", {}).get("kind") == "final_distribution"
        and seen.get("ivanhoe_preference", snapshots["ivanhoe_preference"]["as_of"])
        == seen.get("ivanhoe_primary", snapshots["ivanhoe_primary"]["as_of"])
    )


def sections(get):
    cache = {}

    def retrieve(url):
        if url not in cache:
            try:
                cache[url] = get(url)
            except (NetworkError, Invalid) as exc:
                cache[url] = exc
        body = cache[url]
        if isinstance(body, Exception):
            raise body
        return body

    def preferences():
        body = retrieve(vec.IVANHOE)
        page = Document(body).root
        links = [a.attrs["href"] for a in page.find("a") if a.text() == "3CP results by voting centre"]
        # The official distribution, if present, supersedes all indicative counts.
        if list(page.find(**{"data-results-section": "distribution-of-preferences"})):
            primary, _ = vec.ivanhoe(body)
            if primary["phase"] == "final":
                return vec.preference_count(body, primary)
        if links:
            url = vec.workbook_url(one(links))
            return vec.three_cp(retrieve(url), url)
        primary, _ = vec.ivanhoe(body)
        return vec.preference_count(body, primary)

    return [
        Section("vec_assembly", "VEC Assembly", lambda: vec.statewide(retrieve(vec.ASSEMBLY), "Assembly")),
        Section("vec_council", "VEC Council", lambda: vec.statewide(retrieve(vec.COUNCIL), "Council")),
        Section("abc_assembly", "ABC Assembly", lambda: abc.assembly(retrieve(abc.ASSEMBLY))),
        Section("abc_council", "ABC Council", lambda: abc.council(retrieve(abc.COUNCIL))),
        Section("ivanhoe_primary", "VEC first preferences", lambda: vec.ivanhoe(retrieve(vec.IVANHOE))[0]),
        Section("ivanhoe_booths", "VEC ordinary centres", lambda: vec.booths(retrieve(vec.BOOTHS))),
        Section("ivanhoe_preference", "VEC preference count", preferences),
        Section("abc_ivanhoe", "ABC estimate", lambda: abc.ivanhoe(retrieve(abc.IVANHOE))),
    ]


def review_section(section, state, old, now, correction):
    key = section.key
    observations, seen = state["observations"], state["last_seen"]
    previous = observations.get(key)
    baseline = previous["as_of"] if previous else (old["as_of"] if old else None)
    high = seen.get(key, baseline)

    def outcome(status, reason, source=None):
        result = {"status": status, "reason": reason,
                  "retained": status != "updated", "observed_at": observations.get(key, {}).get("as_of", baseline)}
        if source is not None:
            result["retrieved_as_of"] = source
        emit("source_review", section=key, **result)
        return result

    try:
        observation = section.load()
        if observation is None:
            return outcome("unavailable", "source has no published preference count")
        reported = observation["as_of"]
        received = timestamp(reported)
        require(received <= now + timedelta(minutes=2), "source timestamp is in the future")
        if high and received < timestamp(high):
            return outcome("stale", "source timestamp predates the last verified vintage", reported)
        if observation.get("phase") != "final" and previous and previous.get("phase") == "final":
            return outcome("stale", "source reverted from official final results", reported)
        if key == "ivanhoe_preference" and previous:
            order = {"indicative_2cp": 0, "indicative_3cp": 1, "final_distribution": 2}
            if order[observation["kind"]] < order[previous["kind"]]:
                return outcome("stale", "source reverted to a superseded count", reported)
        if previous:
            def values(result):
                return {k: v for k, v in result.items() if k not in {"as_of", "source"}}
            unchanged = values(previous) == values(observation)
        else:
            unchanged = old is not None and legacy_match(key, observation, old)
        if unchanged:
            seen[key] = reported
            return outcome("unchanged", "verified values match the retained observation", reported)
        require(not high or received != timestamp(high) or correction,
                "changed results at the same source timestamp require a manual correction")
        require(not (key == "abc_ivanhoe" and not observation["candidates"] and
                     previous and previous["candidates"]), "ABC did not publish a replacement estimate")
        require(not (observation.get("ballots", {}).get("ballots") == 0 and (previous or old)),
                "zero-count response cannot replace existing results")
        require(not (key == "abc_assembly" and observation["formal"] == 0 and (previous or old)),
                "zero-count response cannot replace existing results")
        observations[key] = observation
        seen[key] = reported
        return outcome("updated", "validated source observation", reported)
    except NetworkError as exc:
        return outcome("network_failure", str(exc))
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        return outcome("validation_failure", str(exc))


def review(directory, *, get=fetch, now=None, scheduled=False, correction=False):
    now = (now or datetime.now(MELBOURNE)).astimezone(MELBOURNE).replace(microsecond=0)
    state_path = directory / STATE
    state = load_json(state_path) if state_path.exists() else {"schema": 1, "observations": {}, "last_seen": {}}
    require(state["schema"] == 1, "invalid analytical snapshot schema")
    if scheduled and is_final(state):
        emit("review_skipped", reason="VEC confirmed final results in both chambers and Ivanhoe")
        return False
    if scheduled and not 8 <= now.hour <= 22:
        emit("review_skipped", reason="outside Melbourne counting hours")
        return False
    statewide, district = (load_json(directory / f) for f in FILES[:2])
    check_output(statewide, district)
    require(now >= max(timestamp(feed["reviewed_at"]) for feed in (statewide, district)),
            "review clock precedes a published review")
    old = {}
    for chamber in CHAMBERS:
        for source in ("ABC", "VEC"):
            panel = next((p for p in statewide["chambers"]
                          if p["title"].startswith(f"{chamber} — {source} ")), None)
            if panel is not None:
                old[f"{source.lower()}_{chamber.lower()}"] = {**panel, "as_of": legacy_time(panel)}
    old.update({f"ivanhoe_{k}": district[k] for k in ("primary", "booths")})
    old["ivanhoe_preference"] = district["tcp"]

    results = {}
    labels = {}
    for section in sections(get):
        labels[section.key] = section.label
        results[section.key] = review_section(section, state, old.get(section.key), now, correction)
    state.update({"reviewed_at": now.isoformat(), "review": results, "final": is_final(state)})
    data = state["observations"]

    def updated(key):
        return results[key]["status"] == "updated"

    def place(panel, match):
        panels = statewide["chambers"]
        for index, existing in enumerate(panels):
            if match(existing["title"]):
                panels[index] = panel
                return
        panels.append(panel)

    for chamber in CHAMBERS:
        tag = chamber.lower()
        if updated("abc_" + tag):
            place(abc_panel(chamber, data["abc_" + tag]), lambda title: title.startswith(f"{chamber} — ABC "))
        if updated("vec_" + tag):
            observation = data["vec_" + tag]
            panel = vec_panel(chamber, observation)
            if observation["phase"] == "recheck":
                place(panel, lambda title: title == panel["title"])
            else:
                statewide["chambers"] = [p for p in statewide["chambers"]
                                         if p["title"] != f"{chamber} — VEC recheck progress"]
                place(panel, lambda title: title.startswith(f"{chamber} — VEC "))

    if updated("ivanhoe_primary"):
        s = data["ivanhoe_primary"]
        b = s["ballots"]
        phase = {
            "mixed": "VEC reports a mix of primary and rechecked votes.",
            "primary": "Provisional primary count.",
            "final": f"VEC declared {s['winner']} elected.",
        }[s["phase"]]
        district["primary"] = {"as_of": s["as_of"], "source": s["source"], "ballots": b["ballots"],
                               "enrolled_pct": b["enrolled_pct"], "rows": s["rows"],
                               "note": f"{b['formal']:,} formal, {b['informal']:,} informal and "
                                       f"{b['enrolled']:,} enrolled. {phase}"}
    if updated("ivanhoe_booths"):
        s = data["ivanhoe_booths"]
        district["booths"] = {"as_of": s["as_of"], "source": s["source"], "rows": s["rows"],
                             "note": f"{len(s['rows'])} ordinary centres, {s['ordinary_formal']:,} formal "
                                     f"of {s['ordinary_ballots']:,} ballots in this count."}
    if updated("ivanhoe_preference"):
        s = data["ivanhoe_preference"]
        notes = {
            "indicative_3cp": "VEC indicative 3CP supersedes the historical indicative 2CP.",
            "indicative_2cp": "VEC indicative 2CP for the published pairing.",
            "final_distribution": "VEC final distribution of preferences.",
        }
        district["tcp"] = {
            "as_of": s["as_of"], "source": s["source"],
            "candidates": [{k: row[k] for k in ("candidate", "party", "votes")} for row in s["candidates"]],
            "missing_formal": None, "missing_label": None, "reference_pct_second": None,
            "note": f"{notes[s['kind']]} {s['formal']:,} formal ballots in this preference count.",
        }

    def summaries(keys):
        parts = []
        for key in keys:
            result = results[key]
            status = result["status"]
            message = {"updated": "updated", "unchanged": "unchanged, retained", "stale": "stale, retained",
                       "unavailable": "unavailable, retained", "network_failure": "network failure, retained",
                       "validation_failure": "validation failure, retained"}[status]
            parts.append(f"{labels[key]} {message}")
        return " · ".join(parts) + "."

    statewide.update(reviewed_at=now.isoformat(), status=summaries(list(results)[:4]))
    district.update(reviewed_at=now.isoformat(),
                    status="final" if state["final"] else "partial", status_note=summaries(list(results)[4:]))
    check_output(statewide, district)
    for filename, value in zip(FILES, (statewide, district, state), strict=True):
        atomic_json(directory / filename, value)
    emit("review_written", reviewed_at=now.isoformat(), final=state["final"], files=FILES)
    return True


def verify(directory, base_url, *, get=fetch, attempts=10, pause=None):
    from time import sleep
    pause = pause or sleep
    expected = {filename: (directory / filename).read_bytes() for filename in FILES}
    for attempt in range(1, attempts + 1):
        errors = {}
        for filename, content in expected.items():
            try:
                nonce = quote(datetime.now(MELBOURNE).isoformat())
                actual = get(f"{base_url.rstrip('/')}/{filename}?verify={nonce}")
                if actual != content:
                    errors[filename] = "served bytes differ from checkout"
            except (NetworkError, Invalid) as exc:
                errors[filename] = str(exc)
        if not errors:
            emit("publication_verified", url=base_url, files=FILES)
            return
        emit("publication_pending", attempt=attempt, errors=errors)
        if attempt < attempts:
            pause(10)
    raise Invalid("Pages did not serve all three expected snapshots")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("."))
    parser.add_argument("--scheduled", action="store_true")
    parser.add_argument("--correction", action="store_true", help="allow changed data at the same source timestamp")
    parser.add_argument("--verify", metavar="PAGES_URL")
    args = parser.parse_args()
    if args.scheduled and args.correction:
        parser.error("corrections require a manual run")
    try:
        if args.verify:
            verify(args.directory, args.verify, get=lambda url: fetch(url, attempts=1, timeout=5))
        else:
            review(args.directory, scheduled=args.scheduled, correction=args.correction)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        emit("publication_failure", stage="verify" if args.verify else "write", reason=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

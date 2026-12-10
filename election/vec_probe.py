"""Read-only authenticated VEC feed verification using the existing pinned client.

No raw XML, credential, provider URLs, counts or private records leave memory.
This probe does not modify any publication or repository state.
"""
import json
import os
from datetime import datetime, timezone
from hashlib import sha256


def run():
    from vec_live.azure import AzureFeed, TransportError
    from vec_live.schema import (
        REFERENCE_KINDS, extract_inputs, load_references, register_from_repository,
        snapshot,
    )

    if not os.environ.get("VEC_SAS_URL"):
        print("VEC probe: repository secret VEC_SAS_URL is not configured")
        return 1

    def members(feed, blob, info):
        return list(extract_inputs(info.name, feed.fetch(blob)))

    phase = "Azure listing"
    try:
        feed = AzureFeed(os.environ)
        items = list(feed.available())
        phase = "official reference validation"
        refs = {}
        for kind in sorted(REFERENCE_KINDS):
            eligible = [(blob, info) for blob, info in items if info.reference == kind]
            if not eligible:
                raise ValueError("Missing reference")
            # ZIP and XML forms may coexist. Select only identical payloads.
            digests = set()
            for blob, info in eligible:
                entries = members(feed, blob, info)
                if len(entries) != 1 or entries[0][0].reference != kind:
                    raise ValueError("Unexpected reference carrier")
                actual, raw, _ = entries[0]
                digests.add(sha256(raw).hexdigest())
                refs[kind] = (actual, raw)
            if len(digests) != 1:
                raise ValueError("Conflicting reference versions")
        reference = load_references(refs, "production", register_from_repository())
        phase = "latest Assembly and Council XML validation"
        for house, expected in (("L", 88), ("U", 8)):
            eligible = [(blob, info) for blob, info in items
                        if info.house == house and info.published_at and info.variant in ("litepp", "lite", "verbose")]
            if not eligible:
                raise ValueError("No eligible result snapshot")
            preference = {"litepp": 2, "lite": 1, "verbose": 0}
            blob, info = max(eligible, key=lambda item: (
                datetime.fromisoformat(item[1].published_at), preference[item[1].variant]
            ))
            entries = members(feed, blob, info)
            if len(entries) != 1:
                raise ValueError("Unexpected result carrier")
            actual, raw, _ = entries[0]
            parsed = snapshot(actual, raw, reference, "production")
            if len(parsed["results"]) != expected:
                raise ValueError("Incomplete contest coverage")
            if not all(row.get("first") and row["first"]["status"] == "reported"
                       for row in parsed["results"].values()):
                raise ValueError("Incomplete first-preference coverage")
            if sum(row["first"]["formal"]["votes"] for row in parsed["results"].values()) <= 0:
                raise ValueError("Zero-vote snapshot")
            print(json.dumps({"event": "authorised_vec_snapshot_validated",
                              "house": house, "published_at": parsed["publishedAt"],
                              "contests": expected, "variant": parsed["variant"],
                              "warnings": len(parsed["warnings"]),
                              "quarantined": len(parsed["quarantined"])}))
        print("VEC probe: both houses validated; no result data published")
        return 0
    except TransportError:
        # The client classifies transport errors; do not emit any exception text.
        print("VEC probe: authorised access or download failed during " + phase)
        return 1
    except Exception:
        # Provider exceptions may contain SAS URLs or private records.
        print("VEC probe: failed during " + phase)
        return 1


if __name__ == "__main__":
    raise SystemExit(run())

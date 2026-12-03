"""Check that GitHub Pages serves the exact files in this review commit."""

import argparse
import time
from pathlib import Path
from urllib.parse import urlencode

from .common import Invalid, NetworkFailure, fetch, log
from .review import FILES


def verify(site, commit, directory=Path("."), timeout=180):
    expected = {name: (directory / name).read_bytes() for name in FILES}
    deadline = time.monotonic() + timeout
    attempt = 0
    while True:
        attempt += 1
        pending = []
        for name, body in expected.items():
            query = urlencode({"commit": commit, "attempt": attempt})
            try:
                if fetch(f"{site.rstrip('/')}/{name}?{query}") != body:
                    pending.append(name)
            except (NetworkFailure, Invalid):
                pending.append(name)
        if not pending:
            log("deployment_verified", commit=commit, site=site, files=FILES)
            return True
        log("deployment_pending", commit=commit, files=pending, attempt=attempt)
        if time.monotonic() >= deadline:
            log("publication_failure", phase="pages_verification", commit=commit, files=pending)
            return False
        time.sleep(min(10, max(0, deadline - time.monotonic())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site")
    parser.add_argument("commit")
    args = parser.parse_args()
    raise SystemExit(0 if verify(args.site, args.commit) else 1)

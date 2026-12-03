import contextlib
import gzip
import io
import json
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

from live_desk import abc, vec
from live_desk.common import Invalid, MELBOURNE, NetworkError, fetch, timestamp
from live_desk.update import FILES, STATE, is_final, review, verify

FIXTURES = Path(__file__).parent / "fixtures"
WORKBOOK = "https://www.vec.vic.gov.au/-/media/ca49d4e635004519badccec79306281e.xlsx"
NOW = datetime(2026, 12, 3, 16, tzinfo=MELBOURNE)
RESPONSE_FILES = {
    vec.ASSEMBLY: "vec_assembly.html.gz", vec.COUNCIL: "vec_council.html.gz",
    vec.IVANHOE: "vec_ivan.html.gz", vec.BOOTHS: "vec_booths.html.gz",
    abc.ASSEMBLY: "abc_assembly.html.gz", abc.COUNCIL: "abc_council.html.gz",
    abc.IVANHOE: "abc_ivan.html.gz", WORKBOOK: "ivanhoe-3cp.xlsx",
}


def body(url):
    path = FIXTURES / RESPONSE_FILES[url]
    return gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()


def outage(_url):
    raise NetworkError("fixture timeout")


class ReviewTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        for file in FILES[:2]:
            shutil.copyfile(FIXTURES / file, self.directory / file)
        # Keep structured run output out of the unittest log.
        self.log = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.log)
        self.redirect.__enter__()
        self.addCleanup(self.redirect.__exit__, None, None, None)

    def read(self, file):
        return json.loads((self.directory / file).read_text())

    def run_review(self, get=body, *, hour=16, **kwargs):
        return review(self.directory, get=get, now=NOW.replace(hour=hour), **kwargs)

    def statuses(self):
        return {key: value["status"] for key, value in self.read(STATE)["review"].items()}

    def test_fresh_statewide_output(self):
        original = self.read("latest.json")
        self.run_review()
        result = self.read("latest.json")
        self.assertEqual(set(result), set(original))
        self.assertEqual(result["stories"], original["stories"])
        self.assertEqual(result["reviewed_at"], NOW.isoformat())
        by_title = {panel["title"]: panel for panel in result["chambers"]}
        self.assertEqual(by_title["Assembly — VEC provisional first preferences"], original["chambers"][1])
        self.assertIn("3,517,457 ballots", by_title["Assembly — VEC recheck progress"]["note"])
        for title, seats in (("Assembly — ABC calls", 88), ("Council — ABC won or likely", 40)):
            self.assertEqual(sum(row["seats"] for row in by_title[title]["rows"]), seats)
        self.assertTrue(all(s == "updated" for s in self.statuses().values()))

    def test_fresh_ivanhoe_output(self):
        original = self.read("ivanhoe-latest.json")
        self.run_review()
        result = self.read("ivanhoe-latest.json")
        self.assertEqual(set(result), set(original))
        self.assertEqual(result["assessment"], original["assessment"])
        self.assertEqual(result["reviewed_at"], NOW.isoformat())
        self.assertEqual(result["primary"]["ballots"], 40518)
        self.assertEqual(len(result["booths"]["rows"]), 16)
        self.assertTrue(all(set(result[k]) == set(original[k]) for k in ("primary", "booths", "tcp")))
        self.assertEqual(len(result["tcp"]["candidates"]), 3)
        self.assertEqual(result["tcp"]["as_of"], "2026-12-02T20:00:00+11:00")
        self.assertEqual(sum(row["votes"] for row in result["tcp"]["candidates"]), 36635)
        self.assertIsNone(result["tcp"]["missing_formal"])
        self.assertEqual(self.read(STATE)["observations"]["abc_ivanhoe"]["kind"], "modelled_preference_estimate")

    def test_new_page_timestamp_with_same_results_and_older_cache(self):
        self.run_review()
        old = {f: self.read(f) for f in FILES[:2]}
        def later(url):
            return body(url).replace(b"14:15:15", b"15:15:15").replace(b"14:15:07", b"15:15:07")
        self.run_review(later, hour=17)
        self.assertTrue(all(s == "unchanged" for s in self.statuses().values()))
        self.assertEqual(self.read("latest.json")["chambers"], old["latest.json"]["chambers"])
        self.assertEqual(self.read("ivanhoe-latest.json")["primary"], old["ivanhoe-latest.json"]["primary"])
        self.run_review(hour=18)
        self.assertEqual(self.statuses()["vec_assembly"], "stale")
        self.assertEqual(self.statuses()["ivanhoe_booths"], "stale")

    def test_both_outputs_publish_retained_values_after_total_outage(self):
        old = {f: self.read(f) for f in FILES[:2]}
        self.run_review(outage)
        for f in FILES[:2]:
            result = self.read(f)
            self.assertEqual(result["reviewed_at"], NOW.isoformat())
            for key in result.keys() - {"reviewed_at", "status", "status_note"}:
                self.assertEqual(result[key], old[f][key], (f, key))
        self.assertTrue(all(s == "network_failure" for s in self.statuses().values()))
        self.assertTrue(all(item["retained"] for item in self.read(STATE)["review"].values()))

    def test_corrupt_statewide_does_not_block_ivanhoe(self):
        old = self.read("latest.json")
        self.run_review(lambda url: body(url) if url in {vec.IVANHOE, vec.BOOTHS, abc.IVANHOE, WORKBOOK} else b"broken")
        self.assertEqual(self.read("latest.json")["chambers"], old["chambers"])
        self.assertEqual(self.read("ivanhoe-latest.json")["primary"]["ballots"], 40518)
        self.assertEqual(self.statuses()["abc_council"], "validation_failure")

    def test_ivanhoe_outage_does_not_block_statewide(self):
        old = self.read("ivanhoe-latest.json")
        self.run_review(lambda url: outage(url) if url in {vec.IVANHOE, vec.BOOTHS, abc.IVANHOE} else body(url))
        self.assertEqual(self.read("ivanhoe-latest.json")["tcp"], old["tcp"])
        self.assertEqual(self.statuses()["ivanhoe_preference"], "network_failure")
        self.assertEqual(self.statuses()["abc_assembly"], "updated")

    def test_workbook_failure_preserves_3cp_while_other_sections_refresh(self):
        self.run_review()
        original = self.read("ivanhoe-latest.json")["tcp"]
        self.run_review(lambda url: outage(url) if url == WORKBOOK else body(url), hour=17)
        self.assertEqual(self.read("ivanhoe-latest.json")["tcp"], original)
        self.assertEqual(self.statuses()["ivanhoe_preference"], "network_failure")
        self.assertEqual(self.statuses()["ivanhoe_primary"], "unchanged")

    def test_missing_timestamp(self):
        self.run_review(lambda url: body(url).replace(b"Last updated:", b"Generated:") if url == vec.COUNCIL else body(url))
        self.assertEqual(self.statuses()["vec_council"], "validation_failure")
        self.assertEqual(self.statuses()["abc_council"], "updated")

    def test_pre_election_zero_does_not_overwrite(self):
        raw = body(abc.ASSEMBLY)
        prefix, data = raw.split(b">", 1)
        tree = json.loads(data.removesuffix(b"</script>"))
        r = tree["props"]["pageProps"]["component"]["props"]["results"]
        r.update(updated="2026-11-27T18:00:00+11:00", counted="0")
        for row in r["totals"]["parties"]["ALL"]["data"]:
            row.update(seatsWon=0, vote="0.0", voteCount=0)
        zero = prefix + b">" + json.dumps(tree).encode() + b"</script>"
        self.assertEqual(abc.assembly(zero)["formal"], 0)
        self.run_review(lambda url: zero if url == abc.ASSEMBLY else body(url))
        self.assertEqual(self.statuses()["abc_assembly"], "stale")
        r["updated"] = "2026-12-03T15:45:00+11:00"
        zero = prefix + b">" + json.dumps(tree).encode() + b"</script>"
        self.run_review(lambda url: zero if url == abc.ASSEMBLY else body(url), hour=17)
        self.assertEqual(self.statuses()["abc_assembly"], "validation_failure")

    def test_later_recheck_correction_can_reduce_formal_votes(self):
        self.run_review()
        original = self.read(STATE)["observations"]["ivanhoe_primary"]
        def corrected(url):
            raw = body(url)
            if url == vec.IVANHOE:
                return (raw.replace(b"14:15:07", b"15:15:07").replace(b"38,227", b"38,226")
                        .replace(b"2,291", b"2,292").replace(b">202</td>", b">201</td>")
                        .replace(b"5.65%", b"5.66%").replace(b"21.54%", b"21.55%"))
            return raw
        self.run_review(corrected, hour=17)
        updated = self.read(STATE)["observations"]["ivanhoe_primary"]
        self.assertEqual(updated["ballots"]["formal"], original["ballots"]["formal"] - 1)
        self.assertEqual(self.statuses()["ivanhoe_primary"], "updated")

    def test_same_timestamp_change_requires_manual_correction(self):
        self.run_review()
        original = self.read("latest.json")["chambers"]
        def corrected(url):
            raw = body(url)
            return raw.replace(b'"seatsWon": 58', b'"seatsWon": 59') if url == abc.ASSEMBLY else raw
        self.run_review(corrected, hour=17)
        self.assertEqual(self.statuses()["abc_assembly"], "validation_failure")
        self.assertEqual(self.read("latest.json")["chambers"], original)
        self.run_review(corrected, hour=18, correction=True)
        self.assertEqual(self.statuses()["abc_assembly"], "updated")
        self.assertEqual(self.read("latest.json")["chambers"][0]["rows"][0]["seats"], 70)

    def test_official_distribution_supersedes_indicative_count(self):
        self.run_review()
        final = body(vec.IVANHOE).replace(b"14:15:07", b"15:15:07")
        begin = final.index(b"<h3>Successful candidate</h3>")
        end = final.index(b"</p>", begin) + len(b"</p>")
        final = final[:begin] + b"<h3>Elected member</h3><p>LOPEZ RIOS, Oscar</p>" + final[end:]
        formal_distribution = b"""
        <div><h3 data-results-section="distribution-of-preferences">Preference distribution results</h3>
        <table><tr><th>Candidate</th><th>Party</th><th>Votes after distribution</th><th>% votes</th></tr>
        <tr><td>LOPEZ RIOS, Oscar</td><td>Liberal</td><td>19,583</td><td>51.23%</td></tr>
        <tr><td>CRAWLEY, Nina</td><td>The Greens</td><td>18,644</td><td>48.77%</td></tr></table></div>
        """
        final += formal_distribution
        self.run_review(lambda url: final if url == vec.IVANHOE else body(url), hour=17)
        result = self.read("ivanhoe-latest.json")
        state = self.read(STATE)
        self.assertEqual(state["observations"]["ivanhoe_primary"]["winner"], "Oscar Lopez Rios")
        self.assertEqual(state["observations"]["ivanhoe_preference"]["kind"], "final_distribution")
        self.assertEqual(len(result["tcp"]["candidates"]), 2)
        self.assertFalse(state["final"])

    def test_changed_pairing_uses_only_new_counts(self):
        raw = body(vec.IVANHOE)
        new_pair = b"""
        <div><h2 data-results-section="two-candidate-pref-results">Two candidate preferred results</h2>
        <table><tr><th>Party</th><th>Candidate</th><th>Preferred votes</th><th>% preferred votes</th></tr>
        <tr><td>Liberal</td><td>LOPEZ RIOS, Oscar</td><td>19,200</td><td>51.20%</td></tr>
        <tr><td>The Greens</td><td>CRAWLEY, Nina</td><td>18,300</td><td>48.80%</td></tr></table></div>
        """
        start = raw.index(b"<h2>3-candidate-preferred totals</h2>")
        end = raw.index(b"3CP results by voting centre</a>", start)
        end = raw.index(b"</p>", end) + 4
        changed = raw[:start] + new_pair + raw[end:]
        self.run_review(lambda url: changed if url == vec.IVANHOE else body(url))
        result = self.read("ivanhoe-latest.json")["tcp"]
        self.assertEqual([r["party"] for r in result["candidates"]], ["Liberal", "Greens"])
        self.assertIsNone(result["missing_formal"])
        self.assertIsNone(result["reference_pct_second"])

    def test_incorrect_seat_totals_fail_independently(self):
        self.run_review(lambda url: body(url).replace(b'"seatsWon": 58', b'"seatsWon": 98')
                        if url == abc.ASSEMBLY else body(url))
        self.assertEqual(self.statuses()["abc_assembly"], "validation_failure")
        self.assertEqual(self.statuses()["abc_council"], "updated")
        broken = body(abc.COUNCIL).replace(b"lcr-badge\\\">14", b"lcr-badge\\\">19")
        with self.assertRaises(Invalid):
            abc.council(broken)

    def test_duplicate_voting_centres(self):
        duplicates = body(vec.BOOTHS).replace(b"Eaglemont", b"Banyule")
        self.run_review(lambda url: duplicates if url == vec.BOOTHS else body(url))
        self.assertEqual(self.statuses()["ivanhoe_booths"], "validation_failure")
        self.assertEqual(self.statuses()["ivanhoe_primary"], "updated")

    def test_inconsistent_vote_percentages(self):
        self.run_review(lambda url: body(url).replace(b"36.34%", b"46.34%") if url == vec.IVANHOE else body(url))
        self.assertEqual(self.statuses()["ivanhoe_primary"], "validation_failure")
        self.assertEqual(self.statuses()["ivanhoe_preference"], "updated")

    def test_final_schedule_guard_and_manual_override(self):
        documents = {
            "vec_assembly": {"phase": "final"}, "vec_council": {"phase": "final"},
            "ivanhoe_primary": {"phase": "final", "as_of": NOW.isoformat()},
            "ivanhoe_preference": {"kind": "final_distribution", "as_of": NOW.isoformat()},
        }
        state = {"schema": 1, "observations": documents, "last_seen": {}}
        self.assertTrue(is_final(state))
        (self.directory / STATE).write_text(json.dumps(state))
        source = Mock(side_effect=AssertionError("scheduled guard must prevent source access"))
        self.assertFalse(self.run_review(source, scheduled=True))
        source.assert_not_called()
        (self.directory / STATE).unlink()
        self.assertFalse(self.run_review(source, hour=4, scheduled=True))
        self.assertTrue(self.run_review(outage, correction=True))

    def test_publication_verifies_all_files_and_reports_mismatch(self):
        self.run_review()
        def served(url):
            return (self.directory / url.split("?")[0].rsplit("/", 1)[1]).read_bytes()
        verify(self.directory, "https://example.test", get=served, attempts=1)
        with self.assertRaises(Invalid):
            verify(self.directory, "https://example.test", attempts=1,
                   get=lambda url: b"older" if "ivanhoe-latest" in url else served(url))


class TransportTest(unittest.TestCase):
    def test_network_timeout_is_bounded(self):
        opener, pause = Mock(side_effect=TimeoutError("timed out")), Mock()
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(NetworkError):
            fetch("https://example.test", opener=opener, pause=pause, attempts=3, timeout=4)
        self.assertEqual([call.kwargs for call in opener.call_args_list], [{"timeout": 4}] * 3)
        self.assertEqual(pause.call_count, 2)

    def test_melbourne_summer_and_winter_offsets(self):
        self.assertEqual(timestamp("2026-12-03T03:00:00Z").isoformat(), "2026-12-03T14:00:00+11:00")
        self.assertEqual(timestamp("2026-06-03T03:00:00Z").isoformat(), "2026-06-03T13:00:00+10:00")


if __name__ == "__main__":
    unittest.main()

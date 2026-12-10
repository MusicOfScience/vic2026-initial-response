import contextlib
import copy
import io
import json
import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from election import abc, common, publish, review, vec

FIXTURES = Path(__file__).parent / "fixtures"
NOW = common.stamp("2026-12-03T16:00:00+11:00")
WORKBOOK, _ = vec.preference_link((FIXTURES / "district.html").read_bytes())
SOURCE_FILES = {
    abc.ASSEMBLY: "abc.html", abc.COUNCIL: "abcc.html", abc.IVANHOE: "abci.html",
    vec.ASSEMBLY: "assembly.html", vec.COUNCIL: "council.html", vec.IVANHOE: "district.html",
    vec.BOOTHS: "booths.html", WORKBOOK: "ivanhoe-3cp.xlsx",
}


def fixture(name):
    return (FIXTURES / name).read_bytes()


def embedded_body(name, change):
    prefix, raw = fixture(name).split(b">", 1)
    page = json.loads(raw.removesuffix(b"</script>"))
    props = page["props"]["pageProps"]["channelpage"]["components"][0]["component"]["props"]
    change(props["results"])
    return prefix + b">" + json.dumps(page).encode() + b"</script>"


class Adapters(unittest.TestCase):
    def test_vec_chambers_distinguish_recheck_and_primary(self):
        assembly = vec.statewide(fixture("assembly.html"), "Assembly")
        council = vec.statewide(fixture("council.html"), "Council")
        self.assertEqual((assembly.data["kind"], assembly.data["formal"]), ("recheck_progress", 3346611))
        self.assertEqual((council.data["kind"], council.data["formal"]), ("provisional_first_preferences", 1553925))
        self.assertEqual(vec.declarations(fixture("assembly.html"), "Assembly").data["denominator"], 88)
        self.assertEqual(vec.declarations(fixture("council.html"), "Council").data["denominator"], 8)

    def test_abc_allocations_reconcile_each_house(self):
        for adapter, source, total, unresolved in ((abc.assembly, "abc.html", 88, 7),
                                                    (abc.council, "abcc.html", 40, 5)):
            with self.subTest(source=source):
                data = adapter(fixture(source)).data
                self.assertEqual(sum(r["won"] + r["likely"] for r in data["rows"]) + data["unallocated"], total)
                self.assertEqual(data["unallocated"], unresolved)

    def test_council_remaining_summary_is_not_a_party(self):
        prefix, raw = fixture("abcc.html").split(b">", 1)
        page = json.loads(raw.removesuffix(b"</script>"))
        def patch_guide(value):
            if isinstance(value, dict):
                if value.get("name") == "ElectionGuide":
                    html = value["props"]["html"]
                    open_card = ('<li><span class="lcr-pname">Seats remaining</span>'
                                 '<span class="lcr-badge">5</span><span class="lcr-seats">'
                                 + '<i class="open"></i>' * 5 + '</span></li>')
                    start = html.index('class="lcr-parties"')
                    end = html.index("</ul>", start)
                    value["props"]["html"] = html[:end] + open_card + html[end:]
                else:
                    for child in value.values():
                        patch_guide(child)
            elif isinstance(value, list):
                for child in value:
                    patch_guide(child)
        patch_guide(page)
        body = prefix + b">" + json.dumps(page).encode() + b"</script>"
        result = abc.council(body).data
        self.assertEqual(result["unallocated"], 5)
        self.assertNotIn("Seats remaining", [r["party"] for r in result["rows"]])

    def test_bad_seat_total(self):
        body = embedded_body("abc.html", lambda r: r["totals"]["accumulatedParties"]["ALL"]["data"][0]
                             .update(seatsWon=88))
        with self.assertRaisesRegex(common.Invalid, "seat allocations"):
            abc.assembly(body)
        with self.assertRaisesRegex(common.Invalid, "seat total disagrees"):
            abc.council(fixture("abcc.html").replace(b">14</span>", b">13</span>", 1))

    def test_ivanhoe_primary_and_ordinary_centres(self):
        primary = vec.district(fixture("district.html"))
        ordinary = vec.booths(fixture("booths.html"))
        self.assertEqual(primary.data["formal"], 38227)
        self.assertEqual(primary.data["enrolled_pct"], 80.64)
        self.assertEqual(len(ordinary.data["rows"]), 16)
        self.assertEqual(sum(r["formal"] for r in ordinary.data["rows"]), 14116)
        self.assertEqual(ordinary.data["ballots"], 15091)

    def test_duplicate_centres(self):
        with self.assertRaisesRegex(common.Invalid, "duplicate ordinary voting centres"):
            vec.booths(fixture("booths.html").replace(b"Eaglemont", b"Banyule"))

    def test_inconsistent_vote_percentages(self):
        with self.assertRaisesRegex(common.Invalid, "disagrees"):
            vec.district(fixture("district.html").replace(b"21.54%", b"23.54%"))
        with self.assertRaisesRegex(common.Invalid, "disagrees"):
            vec.statewide(fixture("council.html").replace(b"34.03%", b"44.03%"), "Council")

    def test_3cp_download_has_its_own_timestamp_and_denominator(self):
        source, count = vec.preference_link(fixture("district.html"))
        self.assertEqual(count, 3)
        result = vec.preference_workbook(fixture("ivanhoe-3cp.xlsx"), source, count)
        self.assertEqual(result.as_of, common.stamp("2026-12-02T20:00:00+11:00"))
        self.assertEqual(result.data["kind"], "indicative_3cp")
        self.assertEqual(result.data["formal"], 36635)
        self.assertEqual([r["votes"] for r in result.data["candidates"]], [8989, 17275, 10371])

    def test_changed_candidate_pair(self):
        first = abc.ivanhoe(fixture("abci.html")).data

        def change(result):
            paired = result["swingDial"][1]
            paired["name"] = "Anthony Carbines"
            paired["party"]["short"] = "Labor"

        second = abc.ivanhoe(embedded_body("abci.html", change)).data
        self.assertEqual(first["kind"], second["kind"])
        self.assertEqual(first["rows"][1]["candidate"], "Nina Crawley")
        self.assertEqual(second["rows"][1]["candidate"], "Anthony Carbines")

    def test_source_zero_before_counting(self):
        # Use the same ABC payload shape with the fields reset to the
        # pre-count values supplied by ABC's election component.
        def reset(result):
            result.update(counted="0.0", updated="2026-11-27T09:00:00+11:00")
            group = result["totals"]["accumulatedParties"]["ALL"]
            group["countedPct"] = "0.0"
            for row in group["data"]:
                row.update(seatsWon=0, voteCount=0, vote="0.0")

        body = embedded_body("abc.html", reset)
        self.assertEqual(abc.assembly(body).data["unallocated"], 88)
        with contextlib.redirect_stdout(io.StringIO()):
            values = review.read_inputs(FIXTURES)
            review.collect(*values, get=lambda url: body if url == abc.ASSEMBLY else fixture(SOURCE_FILES[url]),
                           clock=lambda: NOW)
        self.assertEqual(values[2]["reviews"]["abc_assembly"]["status"], "validation_failure")
        self.assertEqual(values[0]["chambers"][0], review.read(FIXTURES / "latest.json")["chambers"][0])

    def test_invalid_count_timestamp_and_dst(self):
        with self.assertRaisesRegex(common.Invalid, "missing"):
            vec.district(fixture("district.html").replace(b"Last updated:", b"Other date:"))
        with self.assertRaises(common.Invalid):
            common.stamp("2026-12-03T13:00:00")
        with self.assertRaisesRegex(common.Invalid, "ambiguous or nonexistent"):
            common.local_time("2026-10-04 02:15", "%Y-%m-%d %H:%M")
        winter = common.stamp("2027-07-01T00:00:00Z")
        summer = common.stamp("2026-12-03T00:00:00Z")
        self.assertEqual((winter.hour, summer.hour), (10, 11))

    def test_network_timeouts_retry_twice(self):
        with patch("election.common.urlopen", side_effect=TimeoutError("timed out")) as request, \
                patch("election.common.time.sleep"), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(common.NetworkFailure):
                common.fetch(vec.IVANHOE)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.kwargs["timeout"], 8)


class Reviews(unittest.TestCase):
    def setUp(self):
        self.values = review.read_inputs(FIXTURES)
        self.state, self.district, self.store = self.values
        self.baseline = copy.deepcopy(self.values)

    def collect(self, replacements=None, moment=NOW):
        def get(url):
            if replacements and url in replacements:
                response = replacements[url]
                if isinstance(response, Exception):
                    raise response
                return response
            return fixture(SOURCE_FILES[url])

        with contextlib.redirect_stdout(io.StringIO()):
            review.collect(*self.values, get=get, clock=lambda: moment)

    def status(self, key):
        return self.store["reviews"][key]["status"]

    def test_live_rechecked_assembly_title_is_accepted_without_relabeling(self):
        section = self.state["chambers"][1]
        section["title"] = "Assembly — VEC rechecked first preferences"
        retained = copy.deepcopy(section)
        review.validate_feeds(self.state, self.district)
        self.collect()
        self.assertEqual(self.state["chambers"][1], retained)
        self.assertEqual(self.status("vec_assembly_recheck"), "updated")
        self.assertEqual(self.status("vec_council_primary"), "updated")

    def test_rechecked_alias_does_not_allow_duplicate_assembly_sections(self):
        duplicate = copy.deepcopy(self.state["chambers"][1])
        duplicate["title"] = "Assembly — VEC rechecked first preferences"
        self.state["chambers"].append(duplicate)
        with self.assertRaisesRegex(common.Invalid, "missing or duplicate statewide section"):
            review.validate_feeds(self.state, self.district)

    def test_newer_public_feed_reconciles_older_observation_store(self):
        self.collect()
        old = copy.deepcopy(self.store["sections"]["vec_ivanhoe_primary"])
        old["data"]["formal"] -= 1
        old["as_of"] = old["source_watermark"] = "2026-12-02T14:45:07+11:00"
        self.store["sections"]["vec_ivanhoe_primary"] = old
        retained = copy.deepcopy(self.district["primary"])
        self.collect(moment=NOW + timedelta(minutes=1))
        self.assertEqual(self.status("vec_ivanhoe_primary"), "unchanged")
        self.assertEqual(self.district["primary"], retained)
        self.assertEqual(self.store["sections"]["vec_ivanhoe_primary"]["data"]["formal"], 38227)
        self.assertEqual(self.store["sections"]["vec_ivanhoe_primary"]["as_of"], retained["as_of"])

    def test_conflicting_newer_public_feed_is_not_overwritten(self):
        self.collect()
        old = self.store["sections"]["vec_ivanhoe_primary"]
        old["as_of"] = old["source_watermark"] = "2026-12-02T14:45:07+11:00"
        self.district["primary"]["rows"][0]["votes"] += 1
        retained = copy.deepcopy(self.district["primary"])
        self.collect(moment=NOW + timedelta(minutes=1))
        self.assertEqual(self.status("vec_ivanhoe_primary"), "validation_failure")
        self.assertEqual(self.district["primary"], retained)

    def test_fresh_updates_statewide_feed(self):
        self.collect()
        self.assertEqual(self.state.keys(), self.baseline[0].keys())
        self.assertEqual(self.state["stories"], self.baseline[0]["stories"])
        self.assertEqual(self.state["chambers"][1], self.baseline[0]["chambers"][1])
        self.assertEqual(self.status("vec_assembly_primary"), "unavailable")
        self.assertEqual(self.status("vec_assembly_recheck"), "updated")
        self.assertEqual(self.status("vec_council_primary"), "updated")
        self.assertEqual(self.state["chambers"][0]["rows"][0]["seats"], 69)
        self.assertEqual(self.state["reviewed_at"], NOW.isoformat())

    def test_fresh_updates_ivanhoe_feed_with_historical_2cp(self):
        self.collect()
        self.assertEqual(self.district.keys(), self.baseline[1].keys())
        self.assertEqual(self.district["assessment"], self.baseline[1]["assessment"])
        self.assertEqual(self.district["tcp"], self.baseline[1]["tcp"])
        self.assertEqual(self.district["primary"]["ballots"], 40518)
        self.assertEqual(self.district["booths"]["as_of"], "2026-12-03T14:45:07+11:00")
        self.assertEqual(self.district["reviewed_at"], NOW.isoformat())
        self.assertEqual(self.store["sections"]["abc_ivanhoe"]["data"]["kind"], "modelled_2cp")
        self.assertEqual(self.store["sections"]["vec_ivanhoe_3cp"]["data"]["formal"], 36635)

    def test_later_identical_publication_keeps_original_timestamp_and_rejects_older_cache(self):
        self.collect()
        prior = copy.deepcopy(self.values)
        self.collect({
            vec.IVANHOE: fixture("district.html").replace(b"14:45:07", b"16:45:07"),
            abc.ASSEMBLY: fixture("abc.html").replace(b"14:47:45", b"16:47:45"),
        }, NOW + timedelta(hours=1))
        for key in ("vec_ivanhoe_primary", "abc_assembly"):
            self.assertEqual(self.status(key), "unchanged")
            self.assertNotEqual(self.store["sections"][key]["source_watermark"],
                                self.store["sections"][key]["as_of"])
        self.assertEqual(self.state["chambers"], prior[0]["chambers"])
        self.assertEqual(self.district["primary"], prior[1]["primary"])
        self.collect(moment=NOW + timedelta(hours=2))
        for key in ("vec_ivanhoe_primary", "abc_assembly"):
            self.assertEqual(self.status(key), "stale_data")

    def test_recheck_correction_can_reduce_formal_total(self):
        self.collect()
        original = fixture("district.html")
        corrected = original.replace(b"14:45:07", b"16:45:07").replace(b"38,227", b"38,226")
        corrected = corrected.replace(b"2,291", b"2,292")
        corrected = corrected.replace(b">202</td>", b">201</td>").replace(b"5.65%", b"5.66%").replace(b"21.54%", b"21.55%")
        self.collect({vec.IVANHOE: corrected}, NOW + timedelta(hours=1))
        self.assertEqual(self.status("vec_ivanhoe_primary"), "updated")
        self.assertEqual(self.store["sections"]["vec_ivanhoe_primary"]["data"]["formal"], 38226)
        self.assertEqual(self.store["sections"]["vec_ivanhoe_3cp"]["data"]["formal"], 36635)

    def test_malformed_district_does_not_block_statewide_or_booths(self):
        self.collect({vec.IVANHOE: b"<main>Malformed response</main>"})
        self.assertEqual(self.status("vec_ivanhoe_primary"), "validation_failure")
        self.assertEqual(self.district["primary"], self.baseline[1]["primary"])
        self.assertEqual(self.status("vec_ivanhoe_booths"), "updated")
        self.assertEqual(self.status("abc_assembly"), "updated")

    def test_statewide_network_failure_does_not_block_ivanhoe(self):
        unavailable = common.NetworkFailure("timeout")
        self.collect(dict.fromkeys((abc.ASSEMBLY, abc.COUNCIL, vec.ASSEMBLY, vec.COUNCIL), unavailable))
        self.assertEqual(self.status("abc_assembly"), "network_failure")
        self.assertEqual(self.state["chambers"], self.baseline[0]["chambers"])
        self.assertEqual(self.status("vec_ivanhoe_primary"), "updated")

    def test_all_sources_offline_still_writes_both_outputs(self):
        self.collect(dict.fromkeys(SOURCE_FILES, common.NetworkFailure("timeout")))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            review.write_outputs(path, self.values)
            state, district, store = review.read_inputs(path)
        self.assertEqual(state["chambers"], self.baseline[0]["chambers"])
        self.assertEqual(state["stories"], self.baseline[0]["stories"])
        self.assertIn("retrieval failed", state["status"])
        for key in ("primary", "tcp", "assessment", "booths"):
            self.assertEqual(district[key], self.baseline[1][key])
        self.assertEqual(district["status"], "retained")
        self.assertIn("retrieval failed", district["status_note"])
        self.assertEqual(state["reviewed_at"], NOW.isoformat())
        self.assertEqual(district["reviewed_at"], NOW.isoformat())
        self.assertEqual(store["reviewed_at"], NOW.isoformat())

    def test_workflow_stops_only_after_three_vec_confirmations(self):
        self.collect()
        self.assertFalse(review.final_confirmed(self.store))
        assembly = fixture("assembly.html").replace(b'aria-valuenow="0"', b'aria-valuenow="88"')
        council = fixture("council.html").replace(b'aria-valuenow="0"', b'aria-valuenow="8"')
        # Use VEC's successful candidate block, with the provisional heading removed.
        district = fixture("district.html").replace(b"Provisional results", b"Results")
        district = re.sub(rb"The successful candidate.*?Ivanhoe District\.", b"CRAWLEY, Nina", district)
        self.collect({
            vec.ASSEMBLY: assembly.replace(b"14:45:15", b"16:45:15"),
            vec.COUNCIL: council.replace(b"14:45:15", b"16:45:15"),
            vec.IVANHOE: district.replace(b"14:45:07", b"16:45:07"),
        }, NOW + timedelta(hours=1))
        self.assertTrue(review.final_confirmed(self.store))
        self.assertEqual(self.district["status"], "final")

    def test_deployment_requires_exact_bytes_for_all_files(self):
        self.collect()
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            path = Path(directory)
            review.write_outputs(path, self.values)

            def get(url):
                name = url.split("?", 1)[0].rsplit("/", 1)[1]
                return (path / name).read_bytes()

            with patch("election.publish.fetch", side_effect=get):
                self.assertTrue(publish.verify("https://example.org", "test-commit", path, timeout=0))
            with patch("election.publish.fetch", return_value=b"older deployment"):
                self.assertFalse(publish.verify("https://example.org", "test-commit", path, timeout=0))

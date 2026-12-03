# Victoria 2026 — The morning after

Standalone, public-facing forensic briefing on the Victorian state election of 28 November 2026. The website is a dependency-free static HTML report with interactive vote and seat comparisons, a selected electorate explorer, two parliamentary arithmetic simulators, policy filters and downloadable data.

## Publishing

In GitHub, open Settings → Pages → Build and deployment, select **Deploy from a branch**, choose **main** and **/(root)**, and save. No build command is needed. The report lives at `index.html`.

## Evidence

Fixed morning snapshot dated 29 November 2026. VEC first-preference count at 04:01 AEDT and retained ABC projection extraction at 08:28 AEDT; later source checks returned older cached pages, so the latter was not independently refreshed. This is not a live or certified result. See the site for source links, definitions and limitations. No complete 88-seat or booth-level dataset is included. Data is embedded in the HTML and available through its JSON and filtered CSV downloads.

## Maintenance

Edit the data object and update the visible timestamp, narrative and source notes together; preserve earlier snapshots in Git history. Keep election calls distinct from actual declarations and scenario arithmetic distinct from forecasts.

## Live desk

The [Victorian Election Live Desk workflow](.github/workflows/live-desk.yml) reviews the public VEC and ABC sources hourly at 13 minutes past the hour from 08:00 through 22:59 Melbourne time. The schedule uses `Australia/Melbourne` for AEST and AEDT. A completed review commits both schema-1 website feeds and `live-snapshots.json` together, including when all sections are retained. Each section records its own validation outcome and observation time. The website checks the published feeds every five minutes while open. The historical charts remain dated 29 November.

The workflow requires `contents: write` to push its review commit to the default branch and `pages: write` to request the existing branch-based Pages build. The GitHub Actions bot needs permission to push under any branch rules. No additional secret is required. GitHub skips the implicit Pages build for pushes made with `GITHUB_TOKEN`, so the workflow explicitly requests one and compares all three served files with the review commit. An HTTP 200 alone does not pass this check. Pull-request jobs run fixture tests with read-only permissions.

At cutover, retire the previous scheduled ChatGPT publisher so the Actions workflow is the sole routine writer. For an out-of-hours review or to recover a publication failure, run **Victorian Election Live Desk** manually on `main`. Enable **Allow verified corrections at the same source timestamp** only when the source has corrected an observation under that timestamp. Older snapshots still cannot overwrite newer ones. Scheduled jobs skip source polling after the VEC confirms all 88 Assembly districts, all eight Council regions and the Ivanhoe winner and final distribution. Manual reviews remain available.

### Source boundaries

- VEC statewide pages supply formal first preferences, enrolment, ballots counted and official declaration progress. Assembly recheck totals are a distinct population and appear in a separate panel. The retained cumulative count stays visible during that phase.
- ABC's public party-totals page embeds machine-readable Assembly call data. The ABC Council guide supplies a dated won/likely split and eight regional allocations. Council allocations are checked against both those regions and the statewide total. ABC's reported count progress stays attributed to ABC. Neither its calls nor its likely seats count as VEC declarations.
- Ivanhoe first preferences and ordinary voting centres come from separate VEC tables. The advertised primary XLS returned HTTP 404 when tested. The public, independently dated VEC 3CP workbook is preferred for the indicative count. The historical 2CP URL also returned HTTP 404. The indicative 3CP has its own formal ballot total, and the ABC's separate model has its own pairing and timestamp. The final distribution, when published, supersedes the indicative count. No gap between different ballot populations is used as a missing-centre estimate.
- The Poll Bludger's [2026 results](https://www.pollbludger.net/vic2026/Results/) and The Tally Room's [Victorian election guide](https://www.tallyroom.com.au/vic2026) provide independent context for electorate comparisons and forensic interpretation. They are not dependencies for this workflow.

### Analytical interface and local operation

Read `live-snapshots.json` schema 1 for validated observations grouped by source and section. Each observation has `source` and `as_of`. `last_seen` tracks the newest verified source timestamp even when the published observation did not change. `review` records each attempt's status, reason, retained flag, and timestamps where available. A retained pre-pipeline observation is still available in the corresponding schema-1 site feed until that section has a newly validated observation. Join counts only when both the vintage and ballot population are compatible.

The workflow preserves `latest.json.stories` and `ivanhoe-latest.json.assessment`. A separate analytical process may read the snapshots to prepare new dated, sourced commentary for editorial review. Publish approved commentary through a normal pull request editing those fields. That process can use AI and has no effect on ingestion or publication.

Python 3.12 is used in Actions. There are no third-party Python packages.

```sh
python -m unittest discover -s tests -v

# Exercise the live sources without touching the checkout's published files.
scratch="$(mktemp -d)"
cp latest.json ivanhoe-latest.json "$scratch/"
if test -f live-snapshots.json; then cp live-snapshots.json "$scratch/"; fi
python -m live_desk.update --directory "$scratch"

# Verify a checked-out review against public Pages.
python -m live_desk.update --verify https://musicofscience.github.io/vic2026-initial-response/
```

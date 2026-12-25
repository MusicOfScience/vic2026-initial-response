# Victoria 2026 — The morning after

Standalone, public-facing forensic briefing on the Victorian state election of 28 November 2026. The website is a dependency-free static HTML report with interactive vote and seat comparisons, a selected electorate explorer, two parliamentary arithmetic simulators, policy filters and downloadable data.

## Publishing

In GitHub, open Settings → Pages → Build and deployment, select **Deploy from a branch**, choose **main** and **/(root)**, and save. No build command is needed. The report lives at `index.html`.

## Evidence

Fixed morning snapshot dated 29 November 2026. VEC first-preference count at 04:01 AEDT and retained ABC projection extraction at 08:28 AEDT; later source checks returned older cached pages, so the latter was not independently refreshed. This is not a live or certified result. See the site for source links, definitions and limitations. No complete 88-seat or booth-level dataset is included. Data is embedded in the HTML and available through its JSON and filtered CSV downloads.

## Maintenance

Edit the data object and update the visible timestamp, narrative and source notes together; preserve earlier snapshots in Git history. Keep election calls distinct from actual declarations and scenario arithmetic distinct from forecasts.

## Delayed live desk

The **Election desk** GitHub Actions workflow reviews VEC and ABC results hourly at 12 minutes past the hour, from 08:12 through 22:12 in Australia/Melbourne. It commits both reviewed feeds and the validation record together. Existing numerical observations and their timestamps stay in place when the source is unchanged, older, unavailable or invalid. A single run reviews independent sections, so an outage at one source does not hold up the other sections.

After VEC confirms all 88 Assembly districts, all eight Council regions (40 seats) and the successful Ivanhoe candidate, scheduled runs skip retrieval and commit. **Run workflow** supports a read-only review by default. Select **publish** on the default branch to review and publish after counting, or to retry Pages deployment. If a provider corrects a result without advancing its source timestamp, review the evidence and make the correction to the relevant feed and validation record in a PR. An automatic review flags conflicting values at a retained timestamp. Disable the previous ChatGPT publishing automation at cutover so there is one writer.

Run the tests and exercise the live sources without editing the site files.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 python3 -m election.review --output /tmp/vic-election-review
```

### Source coverage

- VEC statewide pages supply dated aggregate statistics and explicit declaration progress. Assembly recheck totals and first-preference aggregates are different ballot populations. Council aggregates can remain primary-only while newer regional counts advance. The statewide declaration indicators count districts or regions, while ABC allocations count seats.
- VEC’s Ivanhoe district and centre pages supply first preferences and ordinary-centre results. The linked primary `.xls` returned HTTP 404 during verification. The published page is the fallback. The historical Labor–Liberal 2CP page also returned HTTP 404. The current indicative 3CP uses the downloadable workbook’s printed report time, reconciled candidate totals and its own formal ballot denominator. The district feed keeps the historical 2CP, and the district page shows the separate indicative 3CP alongside it.
- ABC embeds dated Assembly and Ivanhoe results in the public pages. The Council guide includes a dated statewide count and provides regional allocations for reconciliation. Assembly seat calls exclude the raw ABC primary shares as some of those shares disagree with their vote totals. ABC Ivanhoe's preference estimate uses the explicit modelled fields, even where the same values appear under other labels. Its sources and vintage stay independent of VEC.
- A missing timestamp or unrecognised page or download layout retains existing observations and produces a visible review status. The latest counting phases and source formats determine coverage. The official final signal has fixture coverage and will need confirmation against the live final pages when they appear.

### Analysis input

`election-snapshots.json` is the deterministic input for a separate analytical process. Its `sections` map contains validated, source-specific observations. Each section records `as_of` for the underlying data and `source_watermark` for the newest validated publication seen, plus the source URL and typed data. An unchanged publication can advance the watermark while leaving `as_of` intact. The `reviews` map reports the current outcome and reason. Some historical observations predate this store and remain in the schema-1 website feeds and Git history.

Editorial updates should use a separate reviewed change to `latest.json`’s `stories` or `ivanhoe-latest.json`’s `assessment`, citing the specific validated observation timestamps. The workflow preserves both fields. Its source notes describe the published numerical observations.

### GitHub permissions and verification

The publishing job uses `contents: write` to push a normal fast-forward commit to the default branch and `pages: write` to request a build with the existing branch-source Pages configuration. The repository’s rules must allow the workflow account to push. Tests use `contents: read`. If GitHub rejects the Pages API call with the workflow token, set `ELECTION_PAGES_TOKEN` to a repository-scoped token with Pages write access. The workflow checks the remote Git ref and independently compares the three public JSON responses against the exact committed files. A Git commit alone is insufficient evidence of deployment.

### Authorised VEC XML verification (read-only)

The existing VEC-approved Azure client is reused at a pinned revision from MusicOfScience/vic-election-2026. Store the full SAS container URL from the VEC email in the repository Actions secret `VEC_SAS_URL`. Never commit or print the URL. On main, select Run workflow with `probe_vec` enabled and `publish` disabled. The additional job lists the approved feed, validates the three V2 references and latest complete snapshots for both chambers in memory, and logs only coverage, timestamps and issue counts. Raw XML and private records are not stored, uploaded or published. This verifies the authorised data path but does not yet substitute feed figures for public-source observations; cross-source reconciliation and confirmation of permitted publication scope precede any promotion. The credential expired on 24 December 2026, after counting had finished, so the probe job was removed from the workflow on 26 December 2026. `election/vec_probe.py` is kept; to run it again, store a new URL in `VEC_SAS_URL` and restore the `vec_probe` job and the `probe_vec` input from git history.

Code and test pushes to main now exercise the public-source review read-only. Only scheduled runs or explicit publish requests write the data feeds. The ChatGPT Election Analytical Desk is read-only.

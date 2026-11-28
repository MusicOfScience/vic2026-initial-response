# Victoria 2026 — The morning after

Standalone, public-facing forensic briefing on the Victorian state election of 28 November 2026. The website is a dependency-free static HTML report with interactive vote and seat comparisons, a selected electorate explorer, two parliamentary arithmetic simulators, policy filters and downloadable data.

## Publishing

In GitHub, open Settings → Pages → Build and deployment, select **Deploy from a branch**, choose **main** and **/(root)**, and save. No build command is needed. The report lives at `index.html`.

## Evidence

Fixed morning snapshot dated 29 November 2026. VEC first-preference count at 04:01 AEDT and retained ABC projection extraction at 08:28 AEDT; later source checks returned older cached pages, so the latter was not independently refreshed. This is not a live or certified result. See the site for source links, definitions and limitations. No complete 88-seat or booth-level dataset is included. Data is embedded in the HTML and available through its JSON and filtered CSV downloads.

## Maintenance

Edit the data object and update the visible timestamp, narrative and source notes together; preserve earlier snapshots in Git history. Keep election calls distinct from actual declarations and scenario arithmetic distinct from forecasts.

## Delayed live desk

`latest.json` is a separate, source-dated update feed. An hourly ChatGPT automation checks VEC and ABC public results, rejects stale or incoherent snapshots, reviews commentary and commits verified updates to main. GitHub Pages deployment can lag. The browser checks the published JSON every five minutes while open; this is not a five-minute scrape. Historical charts below the desk retain their original snapshot. The job's future connector permissions and deployments must be verified as it runs.

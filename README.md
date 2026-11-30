# MLB Hitter Dashboard

**Interactive hitter evaluation · Statcast analytics · Player development research**

A Flask-based analytical platform that connects pitch-level results, swing decisions, bat tracking, three-dimensional contact modeling and forward-looking hitter projections. Built as a companion to the [MLB Pitcher Dashboard](https://github.com/bdrisc/mlb-pitcher-dashboard-flask).

**[Open the live Hitter Dashboard](https://mlb-hitter-dashboard-flask.onrender.com/hitter-dashboard)** · **[Batted Ball Explorer](https://mlb-hitter-dashboard-flask.onrender.com/contact-explorer/)** · **[2027 Projection Lab](https://mlb-hitter-dashboard-flask.onrender.com/projection-lab/)**

> Hosted on Render's free tier; the first request after inactivity may take longer. Deployment of release `ff09344` is confirmed. Hosted API and responsive browser checks passed (see validation below). Third-party data redistribution clearance has not been verified.

## Dashboard preview

*Screenshots captured from the hosted 2026 report during the live browser audit.*

![Hitter performance and bat tracking](docs/images/hitter-performance.png)

![Batted ball contact map](docs/images/hitter-contact-map.png)

![Projection Lab linked scenario](docs/images/hitter-projection.png)

## Features

- **Hitter Report:** traditional and expected batting statistics, contact quality, platoon splits, pitch families, velocity bands, league-relative pitch-location heatmaps and count-level swing decisions. Interactive count and zone multi-select filters combine with the other report filters.
- **Bat Tracking:** measured swing speed, length, angles and contact position, alongside descriptive cSwing+ and dSwing+ indices. Published season values and filtered local measurements are distinguished.
- **Decision quality:** Decision+ and Respected+ use frozen season-level research outputs with explicit eligibility and scope limitations.
- **Batted Ball Explorer:** modeled contact value conditional on exit velocity, launch angle and spray angle, with hypothetical contact scenarios. The embedded profile uses 20–40° elevated-contact summaries. The model sample is not the same population as official season contact statistics.
- **2027 Projection Lab:** frozen wOBA projections and manual or historically linked hypothetical changes. Scenarios are not causal estimates.

## Data scope and architecture

The public Hitter Report contains 50 hitters ranked by published 2026 plate appearances (MLBAM ID breaks ties), preserving all 133,222 selected pitch records. The full local version contains 1,429,320 pitches and 1,335 hitter-season profiles across 2025–2026. The separate research tools retain their original frozen cohorts and are not limited to those 50 hitters.

Python, Flask, SQLAlchemy, SQLite, JavaScript, HTML/CSS, Gunicorn and Docker. The public service uses a sealed read-only SQLite snapshot; no hosted database or startup data refresh is required. Full-league heatmap and decision references are preserved independently of the cohort. Two verified scoring-credit support rows preserve official batting attribution.

## Validation

| Gate | Result |
|---|---:|
| Local regression tests | 214 passed |
| Full local API checks (before presentation-only EV card removal and public packaging) | 44,942 passed |
| Selected responsive browser workflows (before public packaging) | 27 passed |
| Full-local vs public-sample endpoint response pairs | 3,000 matched |
| Snapshot vs local production-container HTTP response pairs | 700 matched |
| Frozen assets and public snapshot file hashes in image | 56 matched |
| [Hosted API response pairs](docs/LIVE_API_AUDIT.json) | 700 matched |
| [Hosted responsive browser workflows](docs/LIVE_BROWSER_AUDIT.json) | 27 passed |

The production container passed a 512 MiB memory cap in a sequential test. This is not a hosted-load or exhaustive filter-combination certification, or a model refit.

## Run the sealed release locally

With Docker running, from this directory (PowerShell):

```powershell
docker build -f Dockerfile.public -t mlb-hitter-dashboard:staged .
$env:SECRET_KEY = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
docker run --rm --memory 512m --memory-swap 512m -p 127.0.0.1:10000:10000 -e SECRET_KEY mlb-hitter-dashboard:staged
```

Open `http://127.0.0.1:10000/hitter-dashboard`. Stop with Ctrl+C. Never commit secrets. The full local database is not part of this candidate. Source tests and tools are included for review; some need local-only source files or reports not distributed here.

## Methodology and sources

See the methodology and parity notes in `docs/` when present. Standard statistics use Baseball Savant/Statcast and FanGraphs source references, reconciled against the local records. Custom metrics are independently developed research outputs, not official MLB or FanGraphs statistics. The app is an independent portfolio project, not affiliated with MLB or FanGraphs. Source attribution is not a redistribution license: see [MLB terms](https://www.mlb.com/official-information/terms-of-use) and [FanGraphs terms](https://www.fangraphs.com/about/terms-of-service). No license to redistribute third-party datasets is asserted.

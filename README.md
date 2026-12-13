# MLB Hitter Dashboard

**Interactive hitter evaluation · Statcast analytics · Player development research**

A Flask-based analytical platform that connects pitch-level results and video scouting, swing decisions, bat tracking, three-dimensional contact modeling and forward-looking hitter projections. Built as a companion to the [MLB Pitcher Dashboard](https://github.com/bdrisc/mlb-pitcher-dashboard-flask).

**[Open the live Hitter Dashboard](https://mlb-hitter-dashboard-flask.onrender.com/hitter-dashboard)** · **[Batted Ball Explorer](https://mlb-hitter-dashboard-flask.onrender.com/contact-explorer/)** · **[2027 Projection Lab](https://mlb-hitter-dashboard-flask.onrender.com/projection-lab/)**

> Hosted on Render's free tier; the first request after inactivity may take longer. This repository includes the verified expanded 2026 top-100 hitter snapshot. Hosted verification of the expanded release is separate from local validation. Third-party data redistribution clearance has not been verified.

## Dashboard preview

![Hitter performance and bat tracking](docs/images/hitter-performance.png)


## Features

- **Hitter Report:** traditional and expected batting statistics, contact quality, platoon splits, pitch families, velocity bands, league-relative pitch-location heatmaps and count-level swing decisions. Interactive count and zone multi-select filters combine with the other report filters.
- **Bat Tracking:** measured swing speed, length, angles and contact position, alongside descriptive cSwing+ and dSwing+ indices. Published season values and filtered local measurements are distinguished.
- **Swing Timing & Two Strike Approach:** filterable contact depth, contextual fair/foul depth deviations, competitive swing mechanics by count, and two-strike survival; integrated pitch-group tables and location heatmaps. Full-league season references remain fixed when filtering.
- **Decision quality:** Decision+ and Respected+ use frozen season-level research outputs with explicit eligibility and scope limitations.
- **Video Review:** chronological pitch-level video queues synchronized with report filters, outcome filters, opposing pitcher context, exit velocity, launch angle and bat speed. The public version links to official MLB Film Room pages; inline playback, automatic advance and theater mode are available in the full local version only.
- **Batted Ball Explorer:** modeled contact value conditional on exit velocity, launch angle and spray angle, with hypothetical contact scenarios. The embedded profile uses 20–40° elevated-contact summaries. The model sample is not the same population as official season contact statistics.
- **2027 Projection Lab:** frozen Challenger F 2027 wOBA projections (463 eligible hitters, training through 2026) and manual or historically linked hypothetical changes. Scenario deltas retain the separate historical response engine and are not causal estimates.

## Data scope and architecture

The public Hitter Report contains 100 hitters ranked by published 2026 plate appearances (MLBAM ID breaks ties), preserving all 251,705 selected pitch records. The full local version contains 1,429,320 pitches and 1,335 hitter-season profiles across 2025–2026. The separate research tools retain their original frozen cohorts and are not limited to those 100 hitters.

Python, Flask, SQLAlchemy, SQLite, JavaScript, HTML/CSS, Gunicorn and Docker. The public service uses a sealed read-only SQLite snapshot; no hosted database or startup data refresh is required. Full-league heatmap and decision references are preserved independently of the cohort. Two verified scoring-credit support rows preserve official batting attribution. A separate read-only video index contains 250,452 official page links across the 100 public hitters (99.50% of physical pitches); the private 2026 index contains 714,335 links (99.66%). No video files or private resolver are included in the production image.

## Validation

| Gate | Result |
|---|---:|
| Local Python regression tests | 226 passed |
| Video UI JavaScript tests | 6 passed |
| Private video browser workflows (manual) | 7 passed |
| Full local API checks (before presentation-only EV card removal and public packaging) | 44,942 passed |
| Selected responsive browser workflows (before public packaging) | 27 passed |
| Expanded full-local vs public-snapshot endpoint response pairs | 6,000 matched |
| Expanded production-container smoke test | 140 requests; all 100 video coverage checks and sampled concurrent requests passed |
| Expanded snapshot and video index hashes in image | Matched |
| [Prior 50-hitter release hosted statistical / video HTTP response pairs](docs/LIVE_VIDEO_AUDIT.json) | 700 / 200 matched |
| [Prior release hosted responsive browser workflows](docs/LIVE_BROWSER_AUDIT.json) | 27 passed (pre-video) |
| Independent public video index audit | Exact private intersection; zero out-of-scope links |

The expanded production container passed a 512 MiB memory cap, with a 202.2 MiB observed peak and no OOM. Earlier hosted evidence applies to the previous 50-hitter release. This is not a hosted-load or exhaustive filter-combination certification, individual clip availability or a model refit.

The full local database is not part of this public release candidate. Source tests and tools are included for review; some need local-only source files or reports not distributed here. Never commit secrets.

## Methodology and sources

See the methodology and parity notes in `docs/` when present. Standard statistics use Baseball Savant/Statcast and FanGraphs source references, reconciled against the local records. Custom metrics are independently developed research outputs, not official MLB or FanGraphs statistics. The app is an independent portfolio project, not affiliated with MLB or FanGraphs. Source attribution is not a redistribution license: see [MLB terms](https://www.mlb.com/official-information/terms-of-use) and [FanGraphs terms](https://www.fangraphs.com/about/terms-of-service). No license to redistribute third-party datasets is asserted.


Swing timing research was informed by [Eric Niesen, *The Anatomy of a Foul Ball*](https://ericniesen.substack.com/p/the-anatomy-of-a-foul-ball). Contact depth is a retrospective timing proxy, not measured swing-start time. See [Swing Timing Methodology](docs/SWING_TIMING.md).

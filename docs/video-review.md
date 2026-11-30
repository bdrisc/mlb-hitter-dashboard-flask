# Hitter Video Review

This feature follows the existing [pitcher Video Review](https://github.com/bdrisc/mlb-pitcher-dashboard-flask/blob/main/docs/video-review.md). Keep its collapsible Video section, stage, navigation, paginated chronological queue, official Film Room link, and local-only theater/playback behavior as the UI baseline. Adapt batter context, pitcher handedness and hitting measurements; do not redesign the dashboard. The backend and UI are implemented in both versions. Only the full local development app can resolve inline clips; the public app exposes official page links.

## Build local index

From the full local hitter dashboard root with its Python environment activated:

```powershell
python -m tools.build_video_index --scope local --links "..\baseball-video-scouting\data\processed\video_matches\**\video_links_matched.csv"
```

The default database is the local DATABASE_URL from the environment/.env, or instance/hitter_dashboard.sqlite3. If your local SQLite file lives elsewhere, add `--database "C:\path\to\hitter.sqlite3"`. PostgreSQL must be loopback. The source is read-only; no schema migration. The command requires the full two-season scope (2025–2026) and indexes only 2026 pitches. Reuse exact matched exports, not the review reports. The builder checks game/pitcher/batter identity and canonical official URLs, rejects conflicting/duplicate play IDs, and atomically replaces the local index only after successful matching. The summary and full per-hitter coverage report distinguish matched official pages from playable media.

Outputs are ignored by Git. Do not commit local indexes, raw CSVs, private data, credentials or video media.

## Build public candidate (separate from deployment)

```powershell
python -m tools.build_video_index --scope public --snapshot-dir public_release_verified --links "..\baseball-video-scouting\data\processed\video_matches\**\video_links_matched.csv"
```

The builder verifies the existing snapshot manifest and parity seal, reads the exact reviewed 50-hitter cohort and binds the candidate metadata to the source snapshot SHA-256. It writes outputs/public_video_links.candidate.sqlite3, never the local index or a deployed artifact. Public links need review and explicit release approval; no direct media resolver in production. The integrated filter contract, UI, security controls and Docker allowlists preserve the frozen statistics and research assets.

## Public release gate

Run the public builder against the sealed snapshot and then `python -m tools.audit_public_video_index` in the full local project. The audit requires exact link intersection with the full private index, matching physical pitch identities, all 50 hitters, and the sealed snapshot hash. Copy only the audited public candidate to `data/public_video_links.sqlite3` in the separate public staging repository. The public Dockerfile includes this sidecar and deliberately excludes local outputs and the Node resolver. Require production-image verification before deployment and hosted verification afterward. Official links do not imply redistribution permission or availability of individual clips.

## Released validation (2026-11-30)

The deployed release is `public-2026-video-v1` (commit `5fd0921`). The independent index audit found 132,470 public links out of 133,222 physical pitches, with exactly the private-index intersection and zero outside-cohort entries. Local Docker and hosted HTTP audits each matched 700 statistical and 200 video responses. The Docker audit also verified all 56 frozen hashes and a peak of 166,551,552 bytes under a 512 MiB cap. See [hosted evidence](LIVE_VIDEO_AUDIT.json).

Run `python -m tools.audit_live_hitter_video --output live_hitter_video_audit_new.json` from the full local project with the original sealed snapshot, private index, local database, frozen assets and independent candidate audit. The script is read-only and refuses to overwrite a report. The earlier live-release workflow and browser reports relate to the pre-video release and must not be reused as evidence for changed runtime files.

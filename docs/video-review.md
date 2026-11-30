# Hitter Video Review — Phase 1

This feature follows the existing [pitcher Video Review](https://github.com/bdrisc/mlb-pitcher-dashboard-flask/blob/main/docs/video-review.md). Keep its collapsible Video section, stage, navigation, paginated chronological queue, official Film Room link, and local-only theater/playback behavior as the UI baseline. Adapt batter context, pitcher handedness and hitting measurements; do not redesign the dashboard. No UI or API is enabled in Phase 1.

## Build local index

From the full local hitter dashboard root with its Python environment activated:

```powershell
python -m tools.build_video_index --scope local --links "..\baseball-video-scouting\data\processed\video_matches\**\video_links_matched.csv"
```

The default database is the local DATABASE_URL from the environment/.env, or instance/hitter_dashboard.sqlite3. If your local SQLite file lives elsewhere, add `--database "C:\path\to\hitter.sqlite3"`. PostgreSQL must be loopback. The source is read-only; no schema migration. The command requires the full two-season scope (2025–2026) and indexes only 2026 pitches. Reuse exact matched exports, not the review reports. The builder checks game/pitcher/batter identity and canonical official URLs, rejects conflicting/duplicate play IDs, and atomically replaces the local index only after successful matching. The summary and full per-hitter coverage report distinguish matched official pages from playable media.

Outputs are ignored by Git. Do not commit local indexes, raw CSVs, private data, credentials or video media.

## Public candidate (separate, not published)

```powershell
python -m tools.build_video_index --scope public --snapshot-dir public_release_verified --links "..\baseball-video-scouting\data\processed\video_matches\**\video_links_matched.csv"
```

The builder verifies the existing snapshot manifest and parity seal, reads the exact reviewed 50-hitter cohort and binds the candidate metadata to the source snapshot SHA-256. It writes outputs/public_video_links.candidate.sqlite3, never the local index or a deployed artifact. Public links need review and explicit release approval; no direct media resolver in production. Later phases will adapt the existing filter contract, UI, security controls, Docker allowlists and release gates without changing the frozen statistics or research assets.

## Public release gate

Run the public builder against the sealed snapshot and then `python -m tools.audit_public_video_index` in the full local project. The audit requires exact link intersection with the full private index, matching physical pitch identities, all 50 hitters, and the sealed snapshot hash. Copy only the audited public candidate to `data/public_video_links.sqlite3` in the separate public staging repository. The public Dockerfile includes this sidecar and deliberately excludes local outputs and the Node resolver. Do not deploy before production-image and live verification. Official links do not imply redistribution permission or availability of individual clips.

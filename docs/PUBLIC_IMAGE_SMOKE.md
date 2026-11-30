# Public image gate

Stop local Flask and start local Docker Desktop. Run from the hitter project root:

```
python -m tools.smoke_public_hitter_image --output public_hitter_image_smoke.json
```

This builds `mlb-hitter-dashboard:public-2026-v1` from the separate `Dockerfile.public`. Only the verified snapshot, approved runtime assets, code and existing audited runtime lock enter the build. The full local database, caches and credentials are excluded. The script refuses remote Docker contexts, creates a temporary loopback-only 512 MiB container and removes it at exit. It checks exact frozen hashes, 700 HTTP response pairs, directory scope, read-only image, and memory observations. The production SQLite URL is forced by the existing snapshot loader; no Neon database or connection is needed. This gate is not a public deployment or a concurrent load test. Retain the report for release staging; do not commit local files or secrets. Before public distribution, confirm authorization to redistribute the Statcast and publisher-derived assets. Standalone research tools preserve their original cohorts.

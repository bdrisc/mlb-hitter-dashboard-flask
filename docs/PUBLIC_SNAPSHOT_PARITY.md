# Public snapshot parity gate

This overlay adds an opt-in read-only SQLite public mode; normal local settings and existing PostgreSQL production mode are unchanged. Do not set PUBLIC_HITTER_SNAPSHOT_DIR for the full local app. No hosting resources are created.

Stop Flask and close writers. From the existing project root:

```
python -m pytest -q
python -m tools.audit_public_hitter_snapshot --candidate public_release_candidate --output-dir public_release_verified --report public_hitter_parity.json
```

The tool validates candidate hashes, freezes the actual full-league leave-one-hitter-out count/hand reference, copies exact supporting official strikeout identities (not extra pitch records), and checks complete JSON endpoint responses for all 50 hitters on 14 filter scenarios plus stats/profile. It compares 3,000 endpoint pairs. Default and sampled-filter parity is not an independent raw-record statistical certification, nor does it certify browser or cloud runtime performance. Both databases are read-only; a new output directory is promoted only after success. If the audit fails, send the separate report, select a fresh report path for retries, and do not deploy. Source database hash is checked on success. No frozen model assets are rewritten.

The public mode requires a passing parity seal in production. Deployment configuration, release packaging, source-distribution permissions, hosted smoke/parity tests, and cloud quota verification remain separate gates. Full-league independently published model assets remain present; the 50-hitter cap applies to the report registry and pitch histories, not the separate research apps' original cohorts.

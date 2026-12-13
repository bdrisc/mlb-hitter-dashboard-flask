# Swing Timing & Two Strike Approach

The public report uses the existing 2026 top-100 hitter cohort. Timing support contains only that cohort's pitch-level derived fields and aggregate league references. The full 2025–2026 private source database and non-cohort timing profiles are not distributed. The new timing manifest binds the sidecar to the existing sealed public snapshot; production additionally requires the timing parity seal.

- Contact depth is the measured intercept ball position relative to batter position (inches), not swing initiation. Ordinary fair/foul contacts with valid depth are included; missing values are not imputed. Foul tips count as whiffs, consistent with the report definitions. IQR is the 75th minus 25th percentile.
- Contextual fair-contact reference is estimated from the full regular-season league, excluding the selected hitter's contacts from the peer estimate. Pitch type, batting side, opponent hand, zone, velocity and count inform the reference with hierarchical fallback; a shrinkage-adjusted player offset excludes the current game. Depth Δ is the mean measured depth minus reference, with negative values deeper and positive values farther forward. Neither direction is a grade. Minimum 20 relevant measured observations for displayed depths/deviations.
- Bat speed and length use the dashboard's local approximation to competitive swings: fastest 90% of measured non-bunt swings per hitter-season, plus qualifying fair-contact swings at least 60 mph with EV at least 90 mph. Qualification precedes count and report filters. This is not a supplied official competitive-swing flag.
- Two-strike approach compares pitches before two strikes with pitches at two strikes. Foul% counts ordinary non-terminal fouls divided by eligible swings. Survival uses completed single-batter physical PAs reaching two strikes; filters select terminal pitches, and foul history comes from the entire PA. Foul/no-foul comparisons are descriptive, not causal. Official batting attribution can differ on substitutions.
- Cards compare against the median qualifying same-season hitter in the same observed batting-side category, excluding the selected hitter; when an explicit batting side is selected, use that category. At least 10 peers and metric-specific qualification floors are required. References remain full-season, not filtered league values.
- Pitch table groups use the existing native pitch family/type/velocity grouping before focus-group drilldown; charts and overview use the selected sample. Heatmaps use 13 stored Statcast zones; the blue-to-red scale is descriptive for depth, not a performance grade. Small or missing samples remain unavailable.

Research inspiration: [Eric Niesen, The Anatomy of a Foul Ball](https://ericniesen.substack.com/p/the-anatomy-of-a-foul-ball). Custom metrics are independent descriptive research, not official MLB statistics or causal/predictive claims.

## Refresh contract

The 2026 public snapshot is frozen. There is no hosted database or recurring source acquisition job for this dashboard. When a new full private source revision is approved, prepare and seal the base top-100 snapshot using the existing snapshot tooling first. Then run the following from the current public repository checkout using the private project's Python environment:

```powershell
$private = "$HOME\Downloads\mlb-hitter-dashboard-flask-phase1-cache-ready\mlb-hitter-dashboard-flask"
$builder = "$HOME\Downloads\PrivateSwingTimingReviewV26\swing_timing_v2_6"
& "$private\.venv\Scripts\python.exe" -m tools.refresh_public_swing_timing `
    --private-root $private `
    --snapshot "PATH_TO_NEW_BASE_SEALED_SNAPSHOT" `
    --output "PATH_TO_NEW_TIMING_ENABLED_SNAPSHOT" `
    --builder-package $builder
```

The refresh command does not mutate the input snapshot, reuse stale references, publish, or deploy. It checks private cache freshness, rebuilds and independently verifies it only when necessary, exports only the public cohort, and reruns exact private/public API parity. A new output directory appears only after the parity seal succeeds. The existing release candidate staging process should consume that directory as its sealed snapshot. Explicitly stage only the approved public sidecar and seals; keep private source/cache and temporary API evidence out of Git. Review the existing snapshot builder's audited coverage constants, ranking policy and season scope before a new season or source revision. This is a repeatable data-refresh stage, not a new ingestion scheduler.

The production factory refuses missing or mismatched timing seals. Never build peer references from the public cohort, copy the full private cache into the repository, or refresh data at hosted request/startup time.

## Hosted verification

`python -m tools.audit_hosted_swing_timing --output hosted-timing/report.json` compares every public full-season profile and sampled filtered/grouped requests with the sealed production snapshot, checks HTML integration and verifies that private/out-of-scope routes remain inaccessible. Run the manual **Hosted swing timing verification** GitHub workflow after a new release goes live; it does not deploy, modify production data, or run on a recurring schedule. The initial workflow runs once when introduced on main.

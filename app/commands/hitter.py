"""Safe administrative commands: explicit initialization and full-league CSV ingestion."""
from __future__ import annotations

import json
from pathlib import Path

import click
from flask.cli import with_appcontext

from app.extensions import db
from app.services.source_audit import audit_sources, discover_sources
from app.services.statcast_ingestion import SourceError, ingest_source, seed_registry


@click.group("hitter")
def hitter_cli():
    """Hitter Dashboard database setup and Statcast administration."""


@hitter_cli.command("init-db")
@with_appcontext
def init_db():
    """Create schema for Phase 1 development (migration workflow planned for production)."""
    db.create_all()
    click.echo("Hitter database schema initialized; original pitcher DB untouched.")


@hitter_cli.command("seed-registry")
@click.argument("path", type=click.Path(path_type=Path, exists=True, dir_okay=False))
@with_appcontext
def seed_players(path: Path):
    try:
        click.echo(json.dumps(seed_registry(path), indent=2))
    except (SourceError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@hitter_cli.command("audit-cache")
@click.argument("path", type=click.Path(path_type=Path, exists=True))
@click.option("--headers-only", is_flag=True, help="Only inspect columns (fast for large caches).")
@click.option("--output", type=click.Path(path_type=Path), default=None)
@with_appcontext
def audit_cache(path: Path, headers_only: bool, output: Path | None):
    """Inspect local Statcast chunks, dates, game counts and column completeness."""
    paths = discover_sources(path)
    if not paths:
        raise click.ClickException("No CSV, CSV.GZ or parquet sources found.")
    report = audit_sources(paths, read_rows=not headers_only)
    serialized = json.dumps(report, indent=2, default=str)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(serialized, encoding="utf-8")
        click.echo(f"Audit saved to {output}")
    else:
        click.echo(serialized)


@hitter_cli.command("ingest")
@click.argument("path", type=click.Path(path_type=Path, exists=True))
@click.option("--allow-partial", is_flag=True, help="Development only; not valid for full dashboard statistics.")
@click.option("--force", is_flag=True, help="Reprocess existing source hash explicitly.")
@click.option("--batch-size", type=click.IntRange(100, 5000), default=2000)
@with_appcontext
def ingest(path: Path, allow_partial: bool, force: bool, batch_size: int):
    """Import a file or recursively import cached Statcast chunks, transactionally by file."""
    files = discover_sources(path)
    if not files:
        raise click.ClickException(f"No Statcast source files found under {path}")
    for src in files:
        # Do not search arbitrary parent directories unless the user explicitly passes them.
        click.echo(f"Processing {src}")
        try:
            report = ingest_source(src, batch_size=batch_size, allow_partial=allow_partial, force=force)
        except (SourceError, ValueError, OSError) as exc:
            raise click.ClickException(f"{src.name}: {exc}") from exc
        click.echo(json.dumps(report, indent=2))


@hitter_cli.command("resolve-players")
@click.option("--batch-size", type=click.IntRange(1, 100), default=50)
@click.option("--all", "all_players", is_flag=True, help="Refresh all hitter names and hand data, not only missing entries.")
@with_appcontext
def resolve_players(batch_size: int, all_players: bool):
    """Resolve MLBAM IDs, official names and handedness via the MLB Stats API."""
    from app.services.player_identity import enrich_registry
    click.echo(json.dumps(enrich_registry(batch_size=batch_size, only_missing=not all_players), indent=2))


@hitter_cli.command('init-phase2')
@with_appcontext
def init_phase2():
    """Add only the separate published FG snapshot table; leave all Statcast data intact."""
    from app.models import FanGraphsSeason
    FanGraphsSeason.__table__.create(bind=db.engine, checkfirst=True)
    click.echo('Phase 2 FanGraphs snapshot table ready. No Statcast records modified.')


@hitter_cli.command('import-fangraphs')
@click.argument('path',type=click.Path(exists=True,dir_okay=False,path_type=Path))
@click.option('--source-url',required=True,help='URL of the exact full-season FG export source.')
@click.option('--as-of',required=True,help='Date of FG export YYYY-MM-DD.')
@click.option('--season',type=click.IntRange(2025,2026),default=None)
@click.option('--crosswalk',type=click.Path(exists=True,dir_okay=False,path_type=Path),default=None,
              help='Verified fg_id,mlbam_id CSV needed when export lacks MLBAM IDs.')
@with_appcontext
def import_fangraphs(path, source_url, as_of, season, crosswalk):
    """Strict, atomic, MLBAM-linked published full-season FanGraphs snapshots."""
    from app.services.fangraphs_published import import_export
    try:
        result=import_export(path,source_url=source_url,as_of=as_of,crosswalk=crosswalk,season=season)
        click.echo(json.dumps(result,indent=2))
    except Exception as exc:
        db.session.rollback()
        raise click.ClickException(str(exc)) from exc

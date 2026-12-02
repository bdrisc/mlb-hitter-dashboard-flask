"""Create a separate, verified 2026 top-50 or top-100 demo snapshot. No cloud or source writes."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import sqlite3
import tempfile
from pathlib import Path

SEASON = 2026
LIMIT = 50
EXPECTED = {2025: (2430, 673, 712528), 2026: (2429, 662, 716792)}
CORE = ('players', 'games', 'pitches', 'hitter_seasons', 'fangraphs_season_snapshots')
OPTIONAL = ('ingestion_runs', 'alembic_version')


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def league_sql():
    # Compile the exact current production query, not a second formula.
    from sqlalchemy.dialects import sqlite
    from app.models import Pitch, Game
    from app.services.league_zone_reference import reference_query
    return str(reference_query(Pitch.__table__, Game.__table__, SEASON).compile(
        dialect=sqlite.dialect(), compile_kwargs={'literal_binds': True}))


def scalar(c, sql, args=()):
    return c.execute(sql, args).fetchone()[0]


def build(database, output, *, reference_sql=None, expected=EXPECTED, limit=LIMIT):
    source = Path(database).resolve(strict=True)
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError('Choose a new output directory; existing files are never replaced.')
    if output == source or source in output.parents:
        raise ValueError('Invalid output path')
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.hitter-public-', dir=output.parent))
    target = stage / 'hitter_demo.sqlite3'
    conn = None
    try:
        # ATTACH is explicitly read-only. The only writable database is the new stage file.
        conn = sqlite3.connect(target.as_uri() + '?mode=rwc', uri=True)
        conn.execute('ATTACH DATABASE ? AS src', (source.as_uri() + '?mode=ro',))
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('BEGIN')
        tables = dict(conn.execute("SELECT name,sql FROM src.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
        if not set(CORE) <= tables.keys() or tables.keys() - set(CORE + OPTIONAL):
            raise ValueError('Unexpected source table inventory: ' + str(sorted(tables)))
        counts = {}
        for year, wanted in expected.items():
            got = (scalar(conn, 'SELECT count(*) FROM src.games WHERE season=? AND game_type=\'R\'', (year,)),
                   scalar(conn, 'SELECT count(*) FROM src.hitter_seasons WHERE season=?', (year,)),
                   scalar(conn, 'SELECT count(*) FROM src.pitches p JOIN src.games g ON p.game_pk=g.game_pk WHERE g.season=? AND g.game_type=\'R\'', (year,)))
            if got != wanted:
                raise ValueError(f'Source coverage {year}: {got}; expected {wanted}. Refusing noncanonical input.')
            counts[str(year)] = dict(zip(('games','hitter_seasons','pitch_rows'),got))
        if scalar(conn, "SELECT count(*) FROM src.games WHERE game_type IS NULL OR game_type!='R' OR season NOT IN (2025,2026)"):
            raise ValueError('Unexpected nonregular-season game in source.')
        # All source PA values must be valid; rank on official published FanGraphs PA.
        rows = conn.execute('SELECT h.mlb_id, p.player_name, f.values_json FROM src.hitter_seasons h JOIN src.players p ON p.mlb_id=h.mlb_id LEFT JOIN src.fangraphs_season_snapshots f ON f.mlb_id=h.mlb_id AND f.season=h.season WHERE h.season=?', (SEASON,)).fetchall()
        ranked = []
        for pid, name, raw in rows:
            pa = json.loads(raw).get('pa') if raw is not None else None
            if not name or isinstance(pa,bool) or not isinstance(pa,(int,float)) or not math.isfinite(pa) or pa < 0 or pa != int(pa):
                raise ValueError(f'Missing/invalid PA or name for MLBAM {pid}')
            ranked.append((pid,name,int(pa)))
        ranked.sort(key=lambda r: (-r[2],r[0]))
        selected = ranked[:limit]
        if len(selected)!=limit or selected[-1][2]<=0:
            raise ValueError('Not enough qualified source players for requested cohort.')
        # Evaluate the full-league reference BEFORE creating any destination table.
        # SQLite resolves the production query's unqualified tables to the attached source.
        cells = [dict(zip(('batter_side','zone','pitches','swings','whiffs'), row))
                 for row in conn.execute(reference_sql if reference_sql is not None else league_sql())]
        cells.sort(key=lambda x:(x['batter_side'],x['zone']))
        if {(x['batter_side'],x['zone']) for x in cells} != {(s,z) for s in ('L','R') for z in (*range(1,10),11,12,13,14)} or len(cells)!=26:
            raise ValueError('Incomplete full-league zone reference.')
        if any(not (0 <= x['whiffs'] <= x['swings'] <= x['pitches'] and x['pitches']>0) for x in cells):
            raise ValueError('Invalid reference denominators.')
        conn.execute('CREATE TEMP TABLE selected_hitters(id INTEGER PRIMARY KEY)')
        conn.executemany('INSERT INTO selected_hitters VALUES (?)', [(r[0],) for r in selected])
        conn.execute('CREATE TEMP TABLE selected_games(id INTEGER PRIMARY KEY)')
        conn.execute('INSERT INTO selected_games SELECT DISTINCT p.game_pk FROM src.pitches p JOIN src.games g ON p.game_pk=g.game_pk WHERE g.season=2026 AND g.game_type=\'R\' AND p.batter_id IN (SELECT id FROM selected_hitters)')
        conn.execute('CREATE TEMP TABLE selected_people(id INTEGER PRIMARY KEY)')
        conn.execute('INSERT INTO selected_people SELECT id FROM selected_hitters')
        conn.execute('INSERT OR IGNORE INTO selected_people SELECT DISTINCT pitcher_id FROM src.pitches WHERE batter_id IN (SELECT id FROM selected_hitters) AND game_pk IN (SELECT id FROM selected_games)')
        predicates = {
            'players':'mlb_id IN (SELECT id FROM selected_people)',
            'games':'game_pk IN (SELECT id FROM selected_games)',
            'pitches':'batter_id IN (SELECT id FROM selected_hitters) AND game_pk IN (SELECT id FROM selected_games)',
            'hitter_seasons':'season=2026 AND mlb_id IN (SELECT id FROM selected_hitters)',
            'fangraphs_season_snapshots':'season=2026 AND mlb_id IN (SELECT id FROM selected_hitters)',
            'alembic_version':'1=1', 'ingestion_runs':'0=1',
        }
        verified = {}
        for t in ('players','games','hitter_seasons','fangraphs_season_snapshots','pitches',*OPTIONAL):
            if t not in tables: continue
            conn.execute(tables[t])
            q=quoted(t); where=predicates[t]
            conn.execute(f'INSERT INTO main.{q} SELECT * FROM src.{q} WHERE {where}')
            n=scalar(conn,f'SELECT count(*) FROM main.{q}')
            m=scalar(conn,f'SELECT count(*) FROM src.{q} WHERE {where}')
            if n!=m or scalar(conn,f'SELECT count(*) FROM (SELECT * FROM main.{q} EXCEPT SELECT * FROM src.{q} WHERE {where})') or scalar(conn,f'SELECT count(*) FROM (SELECT * FROM src.{q} WHERE {where} EXCEPT SELECT * FROM main.{q})'):
                raise ValueError('Exact selected-row parity failed: '+t)
            verified[t]=n
        for sql, in conn.execute("SELECT sql FROM src.sqlite_master WHERE type='index' AND sql IS NOT NULL ORDER BY name"):
            conn.execute(sql)
        if scalar(conn,"SELECT count(*) FROM src.sqlite_master WHERE type IN ('view','trigger')"):
            raise ValueError('Unexpected view/trigger; review before copying.')
        hitter_counts=dict(conn.execute('SELECT batter_id,count(*) FROM main.pitches GROUP BY batter_id'))
        if set(hitter_counts)!={r[0] for r in selected} or verified['hitter_seasons']!=limit or verified['fangraphs_season_snapshots']!=limit:
            raise ValueError('Cohort registry/pitch coverage mismatch.')
        if conn.execute('PRAGMA main.foreign_key_check').fetchone():
            raise ValueError('Foreign-key check failed.')
        conn.commit()
        conn.execute('DETACH DATABASE src')
        conn.execute('VACUUM')
        if conn.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:
            raise ValueError('SQLite integrity check failed.')
        conn.close();conn=None
        reference={'schema_version':1,'season':SEASON,'scope':'full audited MLB regular season, not demo cohort','source_pitch_rows':counts[str(SEASON)]['pitch_rows'],'cells':cells}
        ref=stage/'league_zone_reference_2026.json'
        ref.write_text(json.dumps(reference,indent=2)+'\n',encoding='utf-8')
        report={'status':'PUBLIC_HITTER_SNAPSHOT_PREPARED','season':SEASON,'selection':'FanGraphs published PA descending, MLBAM ID ascending for ties','source_coverage':counts,'cohort':[{'rank':i,'mlbam_id':pid,'name':name,'pa':pa,'pitch_rows':hitter_counts[pid]} for i,(pid,name,pa) in enumerate(selected,1)],'tables':verified,'exact_selected_row_parity':True,'foreign_key_check':'PASS','integrity_check':'PASS','files':{p.name:{'bytes':p.stat().st_size,'sha256':digest(p)} for p in (target,ref)},'limitations':['Local candidate only; no deployment.','Endpoint parity and public reference integration not yet tested.','Ingestion history omitted intentionally; frozen research assets not modified.']}
        (stage/'manifest.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        stage.rename(output)
        return report
    finally:
        if conn is not None:conn.close()
        if stage.exists():shutil.rmtree(stage)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'))
    p.add_argument('--output-dir',type=Path,required=True)
    p.add_argument('--limit',type=int,choices=(50,100),default=LIMIT)
    a=p.parse_args()
    print(json.dumps(build(a.database,a.output_dir,limit=a.limit),indent=2))

if __name__=='__main__':main()

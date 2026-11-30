"""Provenance-checked FanGraphs full-season imports; never infer MLBAM IDs by name."""
from __future__ import annotations

import csv
import hashlib
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select
from app.extensions import db
from app.models import FanGraphsSeason, HitterSeason, Player

# Published values are stored with source labels; no recomputation from filtered pitches.
FG_COLUMNS={
 'PA':'pa', 'AVG':'avg','OBP':'obp','SLG':'slg','OPS':'ops','ISO':'iso','BABIP':'babip',
 'BB%':'bb_pct','K%':'k_pct','wOBA':'woba','wRC+':'wrc_plus','WAR':'war',
 'Off':'off','BsR':'bsr','Def':'def','wRAA':'wraa','wSB':'wsb',
}


def _parse_number(v, *, column):
    if v is None or str(v).strip() in ('', '-', '—', 'N/A'):
        return None
    s=str(v).strip().replace(',','')
    is_pct=s.endswith('%')
    if is_pct:s=s[:-1]
    try: x=float(s)
    except ValueError as ex:raise ValueError(f'Invalid FanGraphs {column}: {v!r}') from ex
    if not (-10000 < x < 100000):raise ValueError(f'Out-of-range FanGraphs {column}: {v!r}')
    if column.endswith('%'):
        x=x/100 if is_pct or abs(x)>1 else x
        if not 0 <= x <= 1:raise ValueError(f'Invalid rate {column}: {v!r}')
    return x


def _read_crosswalk(path):
    if path is None:return {}
    with Path(path).open(encoding='utf-8-sig',newline='') as fh:
        reader=csv.DictReader(fh)
        if not {'fg_id','mlbam_id'} <= set(reader.fieldnames or []):
            raise ValueError('Crosswalk requires fg_id and mlbam_id columns')
        d={}
        for row in reader:
            key=row['fg_id'].strip(); val=int(row['mlbam_id'])
            if key in d and d[key]!=val:raise ValueError(f'Conflicting FG ID {key}')
            d[key]=val
    return d


def import_export(path, *, source_url, as_of, crosswalk=None, season=None):
    """All-or-nothing, strict season+MLBAM linkage. Caller uses explicit CLI."""
    url=urlparse(source_url)
    if url.scheme!='https' or not url.netloc or not (url.hostname=='fangraphs.com' or str(url.hostname).endswith('.fangraphs.com')):
        raise ValueError('An HTTPS FanGraphs source URL is required')
    source_date=date.fromisoformat(as_of)
    mapping=_read_crosswalk(crosswalk)
    raw=Path(path).read_bytes()
    digest=hashlib.sha256(raw).hexdigest()
    rows=[]
    with Path(path).open(encoding='utf-8-sig',newline='') as handle:
        reader=csv.DictReader(handle)
        cols=set(reader.fieldnames or ())
        if not ({'mlbam_id','MLBAMID','key_mlbam'} & cols or
                (mapping and {'playerid','fg_id','IDfg'} & cols)):
            raise ValueError('Export has no MLBAM ID; supply a verified --crosswalk (fg_id,mlbam_id). No name matching.')
        if 'Season' not in cols and 'season' not in cols and season is None:
            raise ValueError('Export missing Season; supply --season 2025/2026')
        if not (set(FG_COLUMNS) & cols):raise ValueError('No supported published FanGraphs statistical columns found')
        for raw_row in reader:
            s=int(raw_row.get('Season') or raw_row.get('season') or season or 0)
            if s not in (2025,2026):raise ValueError(f'Only audited seasons 2025/2026 supported: {s}')
            if season is not None and s!=season:raise ValueError('Export season conflicts with --season')
            fg_id=str(raw_row.get('playerid') or raw_row.get('fg_id') or raw_row.get('IDfg') or '').strip()
            mlbam=str(raw_row.get('mlbam_id') or raw_row.get('MLBAMID') or raw_row.get('key_mlbam') or '').strip()
            if not mlbam:
                if fg_id not in mapping:raise ValueError(f'Unresolved FG player ID: {fg_id!r}')
                mlbam=str(mapping[fg_id])
            pid=int(mlbam)
            if pid<=0:raise ValueError('Invalid MLBAM ID')
            vals={key:_parse_number(raw_row.get(col),column=col) for col,key in FG_COLUMNS.items() if col in raw_row}
            if all(x is None for x in vals.values()):raise ValueError(f'All published fields missing for {pid}/{s}')
            rows.append({'mlb_id':pid,'season':s,'fg_player_id':fg_id or None,
                'values_json':vals,'source_url':source_url,'source_as_of':source_date,
                'file_sha256':digest})
    if not rows:raise ValueError('No export rows')
    keys={(r['mlb_id'],r['season']) for r in rows}
    if len(keys)!=len(rows):raise ValueError('Duplicate MLBAM + season rows')
    people=set(db.session.scalars(select(Player.mlb_id).where(Player.mlb_id.in_({r['mlb_id'] for r in rows}))))
    hit_seasons=set(db.session.execute(select(HitterSeason.mlb_id,HitterSeason.season).where(
        HitterSeason.mlb_id.in_({r['mlb_id'] for r in rows}))).all())
    for row in rows:
        key=(row['mlb_id'],row['season'])
        if row['mlb_id'] not in people or key not in hit_seasons:
            raise ValueError(f'FG export player {key} not present in the verified hitter-season registry')
    for row in rows:db.session.merge(FanGraphsSeason(**row))
    db.session.commit()
    return {'imported_rows':len(rows),'seasons':sorted({r['season'] for r in rows}),
            'sha256':digest,'source_url':source_url,'as_of':as_of,
            'scope':'published full season only; no filtered attribution'}


def read_season(mlbam_id,season, *, is_full_season=True):
    if not is_full_season:
        return {'status':'not_applicable_filtered_scope', 'note':'Published FanGraphs values cannot be attached to RHP/LHP or arbitrary pitch filters.'}
    # Table created through explicit init-phase2; absent table is not an empty snapshot.
    from sqlalchemy import inspect
    if not inspect(db.engine).has_table(FanGraphsSeason.__tablename__):
        return {'status':'not_imported','note':'Run hitter init-phase2 and import a verified FG export to display published season values.'}
    rec=db.session.get(FanGraphsSeason,(mlbam_id,season))
    if rec is None:
        return {'status':'not_imported','note':'No ID-verified FanGraphs season export has been imported for this hitter.'}
    return {'status':'published_full_season','values':rec.values_json,'season':season,
            'source_url':rec.source_url,'source_as_of':rec.source_as_of.isoformat(),
            'source_sha256':rec.file_sha256,'fangraphs_id':rec.fg_player_id}

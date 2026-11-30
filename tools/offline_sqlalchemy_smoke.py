"""Isolated validation of real ORM/ingestion/query code without installed Flask.

Test only. Actual Flask app API tests still require normal requirements-dev.txt.
"""
from __future__ import annotations

import sys
import tempfile
import types
from pathlib import Path

import pandas as pd
import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Session

ROOT = Path(__file__).resolve().parents[1]


class Base(DeclarativeBase):
    pass


def main():
    stub = types.ModuleType('app')
    stub.__path__ = [str(ROOT / 'app')]
    sys.modules['app'] = stub
    ext = types.ModuleType('app.extensions')
    db = types.SimpleNamespace(Model=Base, String=sa.String, Date=sa.Date,
        SmallInteger=sa.SmallInteger, Boolean=sa.Boolean, Text=sa.Text,
        DateTime=sa.DateTime, ForeignKey=sa.ForeignKey)
    ext.db = db
    sys.modules['app.extensions'] = ext

    from app import models
    engine = sa.create_engine('sqlite+pysqlite:///:memory:')
    db.engine = engine
    db.session = Session(bind=engine)
    Base.metadata.create_all(engine)
    from app.services import hitter_queries, statcast_ingestion

    seed = ROOT / 'data/seed_hitter_registry_2025_2026.csv'
    info = statcast_ingestion.seed_registry(seed)
    assert info['players'] == 599, info
    assert info['statcast_pitches_imported'] == 0
    assert hitter_queries.coverage()['pitch_count'] == 0
    assert len(hitter_queries.registry(2026, limit=3000)) == 490

    core = {
        'game_date':'2026-05-01','game_pk':123456,'at_bat_number':1,
        'pitcher':111111,'batter':222222,'balls':0,'strikes':0,
        'game_type':'R','home_team':'BOS','away_team':'NYY','stand':'L',
        'p_throws':'R','inning_topbot':'top','player_name':'Pitcher, Test',
        'batter_name':'Test Hitter',
    }
    from app.services.source_audit import CORE_COLUMNS, HITTER_FEATURES
    rows=[]
    for pitch_number, code, description in [(1, 'FF', 'foul_tip'),(2,'SL','hit_into_play')]:
        rec={k:None for k in CORE_COLUMNS | HITTER_FEATURES}
        rec.update(core,pitch_number=pitch_number,pitch_type=code,description=description)
        if pitch_number==2:
            rec.update(events='single',bb_type='line_drive',launch_speed=100.0,launch_angle=19.0,
                hc_x=120,hc_y=100,bat_speed=75.0,estimated_woba_using_speedangle=.530)
        rows.append(rec)
    data=pd.DataFrame(rows)
    # Regression: no false contact on caught foul tips.
    _,_,pitches,_,_=statcast_ingestion.normalize_chunk(data)
    assert pitches[0]['is_whiff'] is True and pitches[0]['is_contact'] is False
    assert pitches[1]['hc_x'] == 120.0

    with tempfile.TemporaryDirectory() as folder:
        file=Path(folder)/'statcast_2026-05-01_2026-05-01.csv.gz'
        data.to_csv(file,index=False,compression='gzip')
        ingested=statcast_ingestion.ingest_source(file)
        assert ingested['regular_season_accepted']==2
        second=statcast_ingestion.ingest_source(file)
        assert second['status']=='already_ingested'
    assert db.session.scalar(sa.select(sa.func.count()).select_from(models.Pitch))==2
    profile=hitter_queries.profile(222222,2026)
    assert profile['pitch_count']==2
    assert profile['hitter']['name']=='Test Hitter'
    assert profile['field_coverage']['hc_x']['non_null']==1
    fam={x['family']:x['pitches'] for x in profile['pitch_families']}
    assert fam['Fastballs']==1 and fam['Breaking Balls']==1
    cov=hitter_queries.coverage()
    assert cov['pitch_count']==2 and cov['seasons']['2026']['games']==1
    print('PASS ORM schema and hitter indexes, seed registry (599 hitters), directory (490 in 2026),')
    print('     two-pitch full-column ingestion, foul-tip classification, identity, API query services,')
    print('     idempotent source hash, family summaries, and honest non-certified coverage.')

if __name__ == '__main__':
    main()

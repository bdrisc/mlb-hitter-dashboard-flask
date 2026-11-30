"""Read-only Phase 3 audit: all mode partitions, SQL checks and independent raw-source groups.

Quick audit (five hitter IDs, both seasons):
  python -m tools.audit_phase3_analysis --source-root data/cache/statcast --output phase3_audit.json

Full database and source sample (1,335 hitter-seasons in reconciled dataset):
  python -m tools.audit_phase3_analysis --source-root data/cache/statcast --all-db-hitters --output phase3_full_audit.json

The audit neither updates the SQLite/Postgres DB nor changes any caches.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from sqlalchemy import select,func,case,or_
import pandas as pd

from app import create_app
from app.extensions import db
from app.models import Game, HitterSeason, Pitch
from app.services.hitter_stats import OFFICIAL_PA_EVENTS
from app.services.phase3_analysis import build_analysis,validate_filters
from app.services.phase2_queries import get_phase3_analysis

DEFAULT_IDS=(592450,660271,665742,663728,667670)
SOURCE_COLS={'game_type','game_pk','at_bat_number','pitch_number','batter','pitch_type',
             'release_speed','events','p_throws','stand','game_date','description',
             'home_team','away_team','inning_topbot','balls','strikes'}
SOURCE_FASTBALL={'FF','FA','SI','FT','FC'}
SOURCE_BREAKING={'SL','ST','CU','KC','CS','SV'}
SOURCE_OFFSPEED={'CH','FS','FO','SC'}


def source_key(raw):
    return f"{int(raw['game_pk'])}_{int(raw['at_bat_number'])}_{int(raw['pitch_number'])}"


def _source_label(pt,mode,speed=None):
    pt=(str(pt or 'UN') if pd.notna(pt) else 'UN').upper()
    if mode=='types':return pt
    if mode=='families':
        if pt in SOURCE_FASTBALL:return 'Fastballs'
        if pt in SOURCE_BREAKING:return 'Breaking Balls'
        if pt in SOURCE_OFFSPEED:return 'Offspeed'
        return 'Other/Unknown'
    try:v=float(speed)
    except (TypeError,ValueError,OverflowError):return 'missing'
    if not (0<v<130):return 'missing'
    if v<80:return 'lt80'
    if v<85:return '80_84'
    if v<90:return '85_89'
    if v<95:return '90_94'
    if v<100:return '95_99'
    return 'ge100'


def load_source(root,backfill,ids):
    # This only builds rows for requested source-sample hitters, not all MLB.
    out=defaultdict(dict)
    duplicates=Counter()
    for season in (2025,2026):
        inputs=sorted((root/str(season)).glob('*.csv.gz'))
        if not inputs:raise FileNotFoundError(f'Missing Statcast source for {season} at {root}')
        partial=backfill/f'{season}_missing_pitch_events_partial.csv.gz'
        if not partial.is_file():raise FileNotFoundError(f'Missing audited source backfill {partial}')
        inputs.append(partial)
        for file in inputs:
            for chunk in pd.read_csv(file,compression='gzip',usecols=lambda s:s in SOURCE_COLS,
                                     low_memory=False,chunksize=20000):
                if 'batter' not in chunk or 'game_type' not in chunk:
                    raise ValueError(f'Missing source core columns: {file}')
                chunk=chunk[chunk['game_type'].eq('R') & chunk['batter'].isin(ids)]
                if chunk.empty:continue
                for row in chunk.astype(object).where(pd.notna(chunk),None).to_dict('records'):
                    pid=int(row['batter']); key=source_key(row)
                    k=(season,pid)
                    if key in out[k]:duplicates[k]+=1
                    out[k][key]=row
    if any(duplicates.values()):
        raise ValueError(f'Duplicate source pitch keys for sampled hitters: {dict(duplicates)}')
    return out


def _source_partitions(rows,mode):
    counted=Counter();pa_count=Counter()
    for row in rows.values():
        key=_source_label(row.get('pitch_type'),mode,row.get('release_speed'))
        counted[key]+=1
        if str(row.get('events') or '').lower() in OFFICIAL_PA_EVENTS:pa_count[key]+=1
    return {key:{'pitches':value,'pa_ended':pa_count[key]}
            for key,value in counted.items()}


def _sql_velocity():
    speed=Pitch.release_speed
    return case(
        (or_(speed.is_(None),speed<=0,speed>=130),'missing'),
        (speed<80,'lt80'),(speed<85,'80_84'),(speed<90,'85_89'),
        (speed<95,'90_94'),(speed<100,'95_99'),else_='ge100')


def sql_partitions(pid,season,mode):
    key={'families':Pitch.pitch_family,'types':Pitch.pitch_type,'velocity':_sql_velocity()}[mode]
    rows=db.session.execute(select(key.label('bucket'),func.count(Pitch.pitch_id),
        func.sum(case((Pitch.events.in_(list(OFFICIAL_PA_EVENTS)),1),else_=0)))
        .join(Game,Game.game_pk==Pitch.game_pk)
        .where(Pitch.batter_id==pid,Game.season==season).group_by(key)).all()
    return {str(code):{'pitches':int(n),'pa_ended':int(pa or 0)} for code,n,pa in rows}


def _summary(g):
    return {'pitches':g['pitches'],'pa_ended':g['pa_ended']}


def run(*, source_root,backfill_root,all_db_hitters=False,ids=DEFAULT_IDS):
    result={'version':'phase3_pitch_groups_v1','audit':'DB SQL aggregates + independent source groups',
            'source_samples':[],'db_hitter_seasons':[],'api_scope_tests':[],
            'limitations':['CSV source comparison covers only selected sample hitter-seasons',
                           'Database partition checks cover all registered hitter-seasons with --all-db-hitters',
                           'No new independent external MLB leaderboard values were fetched'],
            'data_modified':False}
    app=create_app()
    with app.app_context():
        samples=list(ids)
        for season in (2025,2026):
            all_ids=list(db.session.scalars(select(HitterSeason.mlb_id).where(HitterSeason.season==season)))
            present=set(all_ids)
            for pid in (all_ids if all_db_hitters else samples):
                if pid not in present:continue
                checks={}
                for mode in ('families','types','velocity'):
                    analysis=get_phase3_analysis(pid,season,validate_filters(season=season,group_by=mode))
                    grouped={g['key']:_summary(g) for g in analysis['groups']}
                    independent=sql_partitions(pid,season,mode)
                    checks[f'{mode}_matches_independent_sql']=grouped==independent
                    checks[f'{mode}_pitch_partition']=sum(g['pitches'] for g in grouped.values())==analysis['base_pitches']
                    checks[f'{mode}_pa_partition']=sum(g['pa_ended'] for g in grouped.values())==analysis['stats']['counts']['pa']
                    checks[f'{mode}_mix_share']=abs(sum(g['share_pct'] for g in analysis['groups']) -
                        (100 if analysis['base_pitches'] else 0)) <= .05
                    if mode=='families':
                        # Under a no-bucket full-season request all published values remain full-season.
                        checks['default_full_season_scope']=analysis['is_full_season']
                        if analysis['groups']:
                            one=analysis['groups'][0]
                            focus=get_phase3_analysis(pid,season,validate_filters(
                                season=season,group_by='families',bucket=one['key']))
                            checks['bucket_selection_rows_match']=focus['selected_pitches']==one['pitches']
                            checks['bucket_selection_pa_match']=focus['stats']['counts']['pa']==one['pa_ended']
                            checks['bucket_does_not_change_table_total']=focus['group_totals']['pitches']==analysis['base_pitches']
                            checks['bucket_disables_fangraphs']=focus['published_fangraphs']['status']=='not_applicable_filtered_scope'
                result['db_hitter_seasons'].append({'year':season,'mlbam_id':pid,'checks':checks,'pass':all(checks.values())})
            # API scope tests check a real imported FanGraphs snapshot and filter behavior.
            for pid in samples:
                if pid not in present:continue
                full=get_phase3_analysis(pid,season,validate_filters(season=season))
                filtered=get_phase3_analysis(pid,season,validate_filters(season=season,pitcher_hand='R'))
                result['api_scope_tests'].append({'year':season,'mlbam_id':pid,
                    'unfiltered':full['published_fangraphs']['status'],
                    'filtered':filtered['published_fangraphs']['status'],
                    'pass':filtered['published_fangraphs']['status']=='not_applicable_filtered_scope' and
                        full['published_fangraphs']['status'] in ('published_full_season','not_imported')})
        if source_root is not None:
            source=load_source(source_root,backfill_root,set(samples))
            for season in (2025,2026):
                for pid in samples:
                    if not db.session.get(HitterSeason,(pid,season)):continue
                    raw=source.get((season,pid),{})
                    if not raw:
                        result['source_samples'].append({'year':season,'mlbam_id':pid,'pass':False,
                            'error':'No records found for registered hitter-season in source files'})
                        continue
                    ids_in_db=set(db.session.scalars(select(Pitch.pitch_id).join(Game,Game.game_pk==Pitch.game_pk)
                        .where(Pitch.batter_id==pid,Game.season==season)))
                    checks={'source_pitch_ids_match_database':set(raw)==ids_in_db}
                    for mode in ('families','types','velocity'):
                        actual=sql_partitions(pid,season,mode)
                        independent=_source_partitions(raw,mode)
                        checks[f'{mode}_source_vs_database']=actual==independent
                    result['source_samples'].append({'year':season,'mlbam_id':pid,'pitches':len(raw),
                        'checks':checks,'pass':all(checks.values())})
    result['failed']=sum(not item['pass'] for section in ('db_hitter_seasons','api_scope_tests','source_samples')
                         for item in result[section])
    result['all_checks_pass']=result['failed']==0 and bool(result['db_hitter_seasons']) and (
        bool(result['source_samples']) if source_root is not None else True)
    result['status']=('PHASE3_SOURCE_AND_DB_PASS' if result['all_checks_pass'] and source_root else
                      'PHASE3_DB_PASS' if result['all_checks_pass'] else 'PHASE3_AUDIT_FAILED')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root',type=Path,default=None)
    parser.add_argument('--backfill-root',type=Path,default=Path('certification'))
    parser.add_argument('--hitter-id',type=int,action='append',dest='ids')
    parser.add_argument('--all-db-hitters',action='store_true')
    parser.add_argument('--output',type=Path,default=Path('phase3_audit.json'))
    args=parser.parse_args()
    report=run(source_root=args.source_root,backfill_root=args.backfill_root,
               all_db_hitters=args.all_db_hitters,ids=args.ids or DEFAULT_IDS)
    args.output.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({'status':report['status'],'database_hitter_seasons':len(report['db_hitter_seasons']),
         'source_samples':len(report['source_samples']),'api_scope_samples':len(report['api_scope_tests']),
         'failed':report['failed'],'report':str(args.output)},indent=2))
    if not report['all_checks_pass']:raise SystemExit(2)


if __name__=='__main__':main()

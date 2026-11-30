"""Phase 4 read-only SQL/chart coverage and optional independent source checks.

Usage:
  python -m tools.audit_phase4_visuals --output phase4_audit.json
  python -m tools.audit_phase4_visuals --source-root data/cache/statcast --all-db-hitters --output phase4_full_audit.json

No DB, source cache, published FanGraphs snapshot, or frozen model modification.
"""
from __future__ import annotations
import argparse
import json
from collections import Counter,defaultdict
from pathlib import Path
from sqlalchemy import select,func,and_,or_,case
import pandas as pd
from app import create_app
from app.extensions import db
from app.models import Game,HitterSeason,Pitch
from app.services.hitter_stats import IN_PLAY,TRACKED_DESCRIPTIONS,SWINGING_DESCRIPTIONS
from app.services.phase3_analysis import validate_filters
from app.services.phase4_queries import get_phase4_visuals
from tools.audit_phase3_analysis import DEFAULT_IDS

SOURCE_REQUIRED_COLS={'game_pk','at_bat_number','pitch_number','batter','game_type','description'}
SOURCE_OPTIONAL_COLS={'launch_speed','launch_angle','hc_x','hc_y','plate_x','plate_z','bb_type'}
SOURCE_COLS=SOURCE_REQUIRED_COLS | SOURCE_OPTIONAL_COLS

def sql_checks(pid,year):
    bbe=or_(Pitch.is_bbe.is_(True),Pitch.description.in_(list(IN_PLAY)))
    cond=[Pitch.batter_id==pid,Game.season==year]
    valid_spray=and_(bbe,Pitch.hc_x.between(0,250),Pitch.hc_y.between(0,250))
    valid_evla=and_(bbe,Pitch.launch_speed.between(1,130),Pitch.launch_angle.between(-90,90))
    tracked=and_(~Pitch.pitch_type.in_(['UN','IN']),Pitch.description.in_(list(TRACKED_DESCRIPTIONS)))
    in_window=and_(tracked,Pitch.plate_x.between(-2,2),Pitch.plate_z.between(1,4.8))
    values=db.session.execute(select(
        func.count(Pitch.pitch_id),
        func.sum(case((bbe,1),else_=0)),
        func.sum(case((valid_spray,1),else_=0)),
        func.sum(case((valid_evla,1),else_=0)),
        func.sum(case((in_window,1),else_=0)),
        func.sum(case((tracked,1),else_=0))
    ).join(Game,Game.game_pk==Pitch.game_pk).where(*cond)).one()
    return dict(zip(('pitch_rows','bbe','spray_valid','ev_la_valid','tracked_location_valid','tracked'),
                    (int(x or 0) for x in values)))

def independent_velocity_counts(pid, year):
    """Independently partition every pitch by the saved release_speed field.

    This intentionally does not call Phase 3 velocity_band(): the audit must
    detect when the chart API forgets to select release_speed from the DB.
    """
    mph = Pitch.release_speed
    group = case(
        (or_(mph.is_(None), mph <= 0, mph >= 130), 'missing'),
        (mph < 80, 'lt80'),
        (mph < 85, '80_84'),
        (mph < 90, '85_89'),
        (mph < 95, '90_94'),
        (mph < 100, '95_99'),
        else_='ge100',
    )
    q=(select(group.label('band'),func.count(Pitch.pitch_id))
       .join(Game,Game.game_pk==Pitch.game_pk)
       .where(Pitch.batter_id==pid,Game.season==year)
       .group_by(group))
    return {band:int(n) for band,n in db.session.execute(q).all()}


def check_one(pid,year):
    viz=get_phase4_visuals(pid,year,validate_filters(season=year))
    independent=sql_checks(pid,year)
    checks={key:viz['sample'][key]==independent[key]
            for key in ('pitch_rows','bbe','spray_valid','ev_la_valid','tracked_location_valid')}
    checks.update({
      'count_partitions_cover_pitches':sum(r['pitches'] for r in viz['by_count'])==viz['sample']['pitch_rows'],
      'count_partitions_cover_tracked':sum(r['tracked'] for r in viz['by_count'])==independent['tracked'],
      'time_partitions_cover_bbe':sum(r['bbe'] for r in viz['trends'])==viz['sample']['bbe'],
      'trend_measurements_fit_bbe':all(r['ev_n']<=r['bbe'] and r['barrel_denom']<=r['bbe'] for r in viz['trends']),
      'hand_partitions_not_exceed_pitches':sum(r['pitches'] for r in viz['handedness'])<=viz['sample']['pitch_rows'],
      'sampled_points_bounded':len(viz['spray']['points'])<=2000 and len(viz['ev_la']['points'])<=2000,
      'pitch_heatmap_partition':sum(map(sum,viz['location']['pitches']))==viz['sample']['tracked_location_valid'],
      'swing_heatmap_consistency':all(viz['location']['whiffs'][z][x]<=viz['location']['swings'][z][x]<=viz['location']['pitches'][z][x] for z in range(12) for x in range(12)),
    })
    # Independent velocity-band drilldown regression: compare one populated
    # measured band and, if present, the unmeasured band against SQL. Without
    # release_speed in the API query, the earlier version mislabeled every
    # pitch as 'missing'; these assertions specifically catch that bug.
    velocity_counts=independent_velocity_counts(pid,year)
    measured=next((band for band,n in sorted(velocity_counts.items(),key=lambda x:-x[1])
                   if band!='missing' and n>0),None)
    if measured is not None:
        selection=get_phase4_visuals(pid,year,validate_filters(
            season=year,group_by='velocity',bucket=measured))
        checks['measured_velocity_bucket_matches_sql']=(
            selection['sample']['pitch_rows']==velocity_counts[measured])
    else:
        checks['measured_velocity_bucket_matches_sql']=(
            sum(n for band,n in velocity_counts.items() if band!='missing')==0)
    if velocity_counts.get('missing',0)>0:
        selection=get_phase4_visuals(pid,year,validate_filters(
            season=year,group_by='velocity',bucket='missing'))
        checks['unmeasured_velocity_bucket_matches_sql']=(
            selection['sample']['pitch_rows']==velocity_counts['missing'])
    else:
        checks['unmeasured_velocity_bucket_matches_sql']=True
    # Verify global selected filters and pitch-family drilldown remain scoped.
    sample_pitches=viz['sample']['pitch_rows']
    filtered=get_phase4_visuals(pid,year,validate_filters(season=year,pitcher_hand='L'))
    checks['hand_filter_never_grows_sample']=filtered['sample']['pitch_rows']<=sample_pitches
    filtered=get_phase4_visuals(pid,year,validate_filters(season=year,count='0-0'))
    checks['count_filter_never_grows_sample']=filtered['sample']['pitch_rows']<=sample_pitches
    return {'year':year,'mlbam_id':pid,'checks':checks,'pass':all(checks.values()),'db':independent}

def source_checks(root,backfill_root,ids):
    samples=defaultdict(lambda: {'pitches':set(),'bbe':0,'spray_valid':0,'ev_la_valid':0})
    for year in (2025,2026):
        paths=sorted((root/str(year)).glob('*.csv.gz'))+[backfill_root/f'{year}_missing_pitch_events_partial.csv.gz']
        if any(not p.is_file() for p in paths):raise FileNotFoundError('Missing audited cache or backfill for '+str(year))
        for path in paths:
            for block in pd.read_csv(path,compression='gzip',chunksize=30000,usecols=lambda c:c in SOURCE_COLS,low_memory=False):
                missing=SOURCE_REQUIRED_COLS.difference(block.columns)
                if missing:
                    raise RuntimeError(f'Source {path} missing required fields: {sorted(missing)}')
                subset=block[block['game_type'].eq('R') & block['batter'].isin(ids)]
                if subset.empty:continue
                for r in subset.astype(object).where(pd.notna(subset),None).to_dict('records'):
                    p=int(r['batter']);k=(year,p);entry=samples[k]
                    key=f"{int(r['game_pk'])}_{int(r['at_bat_number'])}_{int(r['pitch_number'])}"
                    if key in entry['pitches']:raise RuntimeError('Duplicate source pitch key '+key)
                    entry['pitches'].add(key)
                    if str(r.get('description') or '').lower() not in IN_PLAY and not r.get('bb_type'):continue
                    entry['bbe']+=1
                    try:
                        x,y=float(r.get('hc_x')),float(r.get('hc_y'))
                        if 0<=x<=250 and 0<=y<=250:entry['spray_valid']+=1
                    except (TypeError,ValueError):pass
                    try:
                        ev,la=float(r.get('launch_speed')),float(r.get('launch_angle'))
                        if 1<=ev<=130 and -90<=la<=90:entry['ev_la_valid']+=1
                    except (TypeError,ValueError):pass
    return samples

def run(source_root=None,backfill_root=Path('certification'),all_db_hitters=False):
    app=create_app();result={'status':'PENDING','db_checks':[],'source_checks':[],
        'frozen_explorer':{},'limitations':['Source CSV comparisons cover only ten sampled hitter-seasons',
        'Batted-Ball Explorer frozen predictions are not retrained or independently reproduced',
        'Browser visuals and static routes require local runtime inspection'],'data_modified':False}
    with app.app_context():
        for year in (2025,2026):
            present=set(db.session.scalars(select(HitterSeason.mlb_id).where(HitterSeason.season==year)))
            ids=sorted(present) if all_db_hitters else [pid for pid in DEFAULT_IDS if pid in present]
            for pid in ids:result['db_checks'].append(check_one(pid,year))
        if source_root is not None:
            source=source_checks(source_root,backfill_root,set(DEFAULT_IDS))
            for year in (2025,2026):
                for pid in DEFAULT_IDS:
                    if not db.session.get(HitterSeason,(pid,year)):continue
                    expected=source.get((year,pid))
                    sql=sql_checks(pid,year)
                    checks={
                      'source_pitch_count':expected is not None and len(expected['pitches'])==sql['pitch_rows'],
                      'source_bbe':expected is not None and expected['bbe']==sql['bbe'],
                      'source_spray':expected is not None and expected['spray_valid']==sql['spray_valid'],
                      'source_ev_la':expected is not None and expected['ev_la_valid']==sql['ev_la_valid'],
                    }
                    result['source_checks'].append({'year':year,'mlbam_id':pid,'checks':checks,'pass':all(checks.values())})
        folder=Path(app.root_path)/'contact_explorer'
        if (folder/'PHASE4_FROZEN_SOURCE.json').exists():
            from tools.install_phase4_explorer import validate
            try:
                manifest=validate(folder)
                stored=json.loads((folder/'PHASE4_FROZEN_SOURCE.json').read_text(encoding='utf8'))
                if stored.get('files')!=manifest['files']:
                    raise RuntimeError('Frozen files do not match their installed SHA-256 manifest')
                result['frozen_explorer']={'installed':True,'files':len(manifest['files']),
                                           'published_overlay_counts':manifest['published_overlay_counts'],
                                           'commit':manifest['frozen_commit']}
            except Exception as e:result['frozen_explorer']={'installed':False,'error':str(e)}
        else:result['frozen_explorer']={'installed':False,'error':'Frozen assets not staged'}
    result['failed']=sum(not row['pass'] for section in ('db_checks','source_checks') for row in result[section])
    result['passed']=(result['failed']==0 and bool(result['db_checks']) and bool(result['frozen_explorer'].get('installed')))
    result['status']='PHASE4_DATA_AND_FROZEN_ASSETS_PASS' if result['passed'] else 'PHASE4_REVIEW_REQUIRED'
    return result

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--all-db-hitters',action='store_true')
    p.add_argument('--source-root',type=Path)
    p.add_argument('--backfill-root',type=Path,default=Path('certification'))
    p.add_argument('--output',type=Path,default=Path('phase4_audit.json'))
    a=p.parse_args()
    report=run(source_root=a.source_root,backfill_root=a.backfill_root,all_db_hitters=a.all_db_hitters)
    a.output.write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps({'status':report['status'],'database_hitter_seasons':len(report['db_checks']),
                      'source_samples':len(report['source_checks']),'failed':report['failed'],
                      'frozen_explorer':report['frozen_explorer'],'report':str(a.output)},indent=2))
    if not report['passed']:raise SystemExit(2)
if __name__=='__main__':main()

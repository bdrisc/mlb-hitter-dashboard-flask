"""Read-only Phase 2 audit: independently cross-check raw cache and DB hitter profiles.

Run via: python -m tools.audit_phase2_stats --source-root data/cache/statcast
It compares raw CSV/GZ rows and event formulas against calculated database
profiles. To test every hitter's DB algebra, add --all-db-hitters (takes longer).
"""
from __future__ import annotations
import argparse
import json
from collections import Counter,defaultdict
from pathlib import Path
import pandas as pd
from sqlalchemy import select,func

from app import create_app
from app.extensions import db
from app.models import Game,Pitch,HitterSeason
from app.services.hitter_stats import OFFICIAL_PA_EVENTS, WALKS, HBP, SAC_BUNTS,SAC_FLIES,CI,HITS,STRIKEOUTS
from app.services.phase2_queries import get_stats

SCANNED=['game_type','game_pk','at_bat_number','pitch_number','batter','events','description',
         'launch_speed','launch_angle','bb_type','bat_speed', 'pitch_type','p_throws','zone',
         'launch_speed_angle','estimated_ba_using_speedangle','estimated_slg_using_speedangle',
         'estimated_woba_using_speedangle','woba_denom']
DEFAULT=[592450,660271,665742,663728,667670]  # Judge, Ohtani, Soto, Raleigh, Rooker
# Frozen MLB/Baseball Savant source checkpoints (full regular season, 2025/26).
OFFICIAL_FIXTURES={
 (2025,592450):{'pa':679,'ab':541,'h':179,'hr':53,'bb':124,'so':160,'avg':.331,'obp':.457,'slg':.688},
 (2026,592450):{'pa':285,'ab':237,'h':57,'hr':18,'bb':43,'so':85,'avg':.241,'obp':.360,'slg':.511},
 (2025,663728):{'pa':705,'ab':596,'h':147,'hr':60,'bb':97,'so':188,'avg':.247,'obp':.359,'slg':.589},
}


def source_samples(root, backfill, ids):
    """Read both source seasons and the already reconciled partial-event backfills.

    No import or DB mutation. Missing cached seasons is a HARD audit failure.
    """
    out=defaultdict(list)
    for year in (2025,2026):
        directory=root/str(year)
        files=sorted(directory.glob('*.csv.gz'))
        if not files:raise FileNotFoundError(f'No audited 119-column cache: {directory}')
        partial=backfill/f'{year}_missing_pitch_events_partial.csv.gz'
        if not partial.is_file():raise FileNotFoundError(f'Missing reconciled backfill: {partial}')
        files.append(partial)
        for path in files:
            print('Reading source:',path,flush=True)
            # Streaming chunk iteration (read_csv chunk reader is not context-managed on all pandas versions)
            for part in pd.read_csv(path,compression='gzip',usecols=lambda x:x in SCANNED,
                                    chunksize=25000,low_memory=False):
                if 'game_type' not in part:raise ValueError(f'No game_type in {path}')
                part=part[part.game_type.eq('R') & part.batter.isin(ids)]
                if part.empty:continue
                for item in part.to_dict('records'):
                    item['_year']=year
                    out[(year,int(item['batter']))].append(item)
    return out


def independent_source_summary(rows):
    """Independent arithmetic from source event labels, not the dashboard calculator."""
    data=pd.DataFrame(rows)
    if data.empty:return {'pitches':0,'pa':0,'ab':0,'h':0,'hr':0,'bb':0,'so':0,'keys':set()}
    ev=data.events.fillna('').str.lower()
    official=ev.isin(OFFICIAL_PA_EVENTS)
    ab=official & ~ev.isin(WALKS|HBP|SAC_FLIES|SAC_BUNTS|CI)
    keys={f'{int(r.game_pk)}_{int(r.at_bat_number)}_{int(r.pitch_number)}' for r in data.itertuples()}
    return {'pitches':len(data),'pa':int(official.sum()),'ab':int(ab.sum()),
      'h':int(ev.isin(HITS).sum()),'hr':int((ev=='home_run').sum()),
      'bb':int(ev.isin(WALKS).sum()),'so':int(ev.isin(STRIKEOUTS).sum()),
      'keys':keys,'raw_rows':len(data),'unique_keys':len(keys),
      'bbes':int(data.description.isin(['hit_into_play','hit_into_play_no_out','hit_into_play_score']).sum())}


def source_metric_checks(source_rows, actual, year):
    """Independent pandas arithmetic for source events and tracked BBE."""
    frame=pd.DataFrame(source_rows)
    e=frame.events.fillna('').str.lower()
    h=int(e.isin(HITS).sum());hr=int((e=='home_run').sum())
    ab=actual['counts']['ab'];pa=actual['counts']['pa']
    walks=int(e.isin(WALKS).sum());hbp=int(e.isin(HBP).sum());sf=int(e.isin(SAC_FLIES).sum())
    so=int(e.isin(STRIKEOUTS).sum())
    singles=int((e=='single').sum());doubles=int((e=='double').sum());triples=int((e=='triple').sum())
    tb=singles+2*doubles+3*triples+4*hr
    ratio=lambda a,b:round(a/b,6) if b else None
    checks={
       'independent_avg':actual['traditional']['avg']['value']==ratio(h,ab),
       'independent_obp':actual['traditional']['obp']['value']==ratio(h+walks+hbp,ab+walks+hbp+sf),
       'independent_slg':actual['traditional']['slg']['value']==ratio(tb,ab),
       'independent_bb_pct':actual['traditional']['bb_pct']['value']==ratio(walks,pa),
       'independent_k_pct':actual['traditional']['k_pct']['value']==ratio(so,pa),
    }
    bbe=frame[frame.description.isin(['hit_into_play','hit_into_play_no_out','hit_into_play_score']) |
              frame.bb_type.notna()]
    ev=pd.to_numeric(bbe.launch_speed,errors='coerce')
    ev=ev[(ev>0)&(ev<=130)]
    checks['independent_hard_hit_pct']=actual['contact_quality']['hard_hit_pct']['value']==ratio(int((ev>=95).sum()),len(ev))
    klass=pd.to_numeric(bbe.launch_speed_angle,errors='coerce')
    good=klass.isin(range(1,7))
    checks['independent_barrel_pct']=(actual['contact_quality']['barrel_pct']['value']
                                      ==ratio(int((klass==6).sum()),int(good.sum())))
    swings={'swinging_strike','swinging_strike_blocked','foul','foul_tip',
            'hit_into_play','hit_into_play_no_out','hit_into_play_score',
            'missed_bunt','foul_bunt','bunt_foul_tip','swinging_pitchout'}
    whiffs={'swinging_strike','swinging_strike_blocked','foul_tip','missed_bunt','swinging_pitchout'}
    descriptions=swings | {'ball','blocked_ball','called_strike','hit_by_pitch','pitchout'}
    allowed=frame[(frame.pitch_type.notna()) & ~frame.pitch_type.isin(['UN','IN']) &
                  frame.description.isin(descriptions)]
    nsw=int(allowed.description.isin(swings).sum());nwh=int(allowed.description.isin(whiffs).sum())
    checks['independent_swing_pct']=actual['discipline']['swing_pct']['value']==ratio(nsw,len(allowed))
    checks['independent_whiff_pct']=actual['discipline']['whiff_pct']['value']==ratio(nwh,nsw)
    return checks


def sql_independent_summary(pid,year):
    query=(select(Pitch.events,func.count(Pitch.pitch_id)).join(Game,Game.game_pk==Pitch.game_pk)
       .where(Pitch.batter_id==pid,Game.season==year).group_by(Pitch.events))
    groups=dict(db.session.execute(query).all())
    c=lambda names:sum(n for k,n in groups.items() if k in names)
    pa=c(OFFICIAL_PA_EVENTS)
    return {'pitches':sum(groups.values()),'pa':pa,
      'ab':pa-c(WALKS|HBP|SAC_FLIES|SAC_BUNTS|CI),
      'h':c(HITS),'hr':groups.get('home_run',0),
      'bb':c(WALKS),'so':c(STRIKEOUTS)}


def run(source_root, backfill_root, samples, all_db_hitter=False):
    report={'definition':'phase2_statcast_v3_measured_expected','source':'prepared 119-column cache + backfill',
        'audit_type':'independent source arithmetic vs database calculated profiles',
        'sample_hitters':samples,'source_checks':[],'db_invariants':[], 'official_checkpoints':[],
        'notes':['No database writes','Source is the audited 119-column extraction, not an independently re-downloaded official player leaderboard']}
    app=create_app()
    with app.app_context():
        if all_db_hitter:
            ids_by_year={y:list(db.session.scalars(select(HitterSeason.mlb_id).where(HitterSeason.season==y))) for y in (2025,2026)}
        else:ids_by_year={y:samples for y in (2025,2026)}
        for year,ids in ids_by_year.items():
            for pid in ids:
                stats=get_stats(pid,year,None)
                if stats is None:continue
                independent=sql_independent_summary(pid,year)
                actual={k:stats['counts'].get(k) for k in ('pitches','pa','ab','h','hr','bb','so')}
                checks={k:actual[k]==independent[k] for k in actual}
                c=stats['counts']
                checks.update({'h_le_ab':c['h']<=c['ab'],
                    'hit_components_equal_h':sum(c[k] for k in ('single','double','triple','hr'))==c['h'],
                    'tb_identity':c['tb']==(c['single']+2*c['double']+3*c['triple']+4*c['hr']),
                    'ab_pa_breakdown':c['pa']==c['ab']+c['bb']+c['hbp']+c['sf']+c['sh']+c['ci'],
                    'no_unrecognized_terminal_events':not stats['review_flags'].get('unknown_terminal_events',0),
                    'no_measurement_denominator_gt_bbe':stats['denominators']['bbe_ev']<=c['bbe'],
                })
                report['db_invariants'].append({'season':year,'mlbam_id':pid,'checks':checks,'pass':all(checks.values())})
        if source_root is not None:
            raw=source_samples(source_root,backfill_root,set(samples))
            for year in (2025,2026):
                for pid in samples:
                    rows=raw.get((year,pid),[])
                    sampled=independent_source_summary(rows)
                    if sampled['pitches']==0:continue
                    stats=get_stats(pid,year,None)
                    if stats is None:raise RuntimeError(f'Missing player {pid} in database')
                    known=set(db.session.scalars(select(Pitch.pitch_id).join(Game,Game.game_pk==Pitch.game_pk)
                        .where(Pitch.batter_id==pid,Game.season==year)))
                    keys=sampled.pop('keys')
                    checks={k:sampled[k]==stats['counts'][k] for k in ('pitches','pa','ab','h','hr','bb','so')}
                    checks['exact_source_pitch_id_keyset']=keys==known
                    checks['no_source_duplicate_keys']=sampled['raw_rows']==sampled['unique_keys']
                    checks['bbe_equals_source_description']=sampled['bbes']==stats['counts']['bbe']
                    checks.update(source_metric_checks(rows,stats,year))
                    if official := OFFICIAL_FIXTURES.get((year,pid)):
                        official_checks={k: (round(stats['traditional'][k]['value'],3)==v if k in ('avg','obp','slg')
                            else stats['counts'][k]==v) for k,v in official.items()}
                        report['official_checkpoints'].append({'season':year,'mlbam_id':pid,
                            'checks':official_checks,'pass':all(official_checks.values())})
                    report['source_checks'].append({'season':year,'mlbam_id':pid,'raw_source':sampled,
                           'database_counts':{k:stats['counts'][k] for k in ('pitches','pa','ab','h','hr','bb','so','bbe')},
                           'checks':checks,'pass':all(checks.values())})
    report['all_checks_pass']=bool(report['db_invariants']) and all(
        row['pass'] for category in ('db_invariants','source_checks','official_checkpoints') for row in report[category])
    report['status']='PHASE2_SOURCE_AND_DB_SAMPLE_PASS' if report['all_checks_pass'] and report['source_checks'] else (
        'PHASE2_DB_ALGEBRA_ONLY_PASS' if report['all_checks_pass'] else 'PHASE2_AUDIT_FAILED')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root',type=Path,default=None,
                        help='Prepared cache root containing 2025 and 2026 CSV.GZ chunks.')
    parser.add_argument('--backfill-root',type=Path,default=Path('certification'))
    parser.add_argument('--hitter-id',type=int,action='append',dest='ids')
    parser.add_argument('--all-db-hitters',action='store_true')
    parser.add_argument('--output',type=Path,default=Path('phase2_audit.json'))
    args=parser.parse_args()
    result=run(args.source_root,args.backfill_root,args.ids or DEFAULT,args.all_db_hitters)
    args.output.write_text(json.dumps(result,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'status':result['status'],'source_checks':len(result['source_checks']), 'official_checkpoints':len(result['official_checkpoints']),
                      'db_invariants':len(result['db_invariants']),
                      'failed':sum(not r['pass'] for c in ('db_invariants','source_checks','official_checkpoints') for r in result[c]),
                      'report':str(args.output)},indent=2))
    if not result['all_checks_pass']:raise SystemExit(2)

if __name__=='__main__':main()

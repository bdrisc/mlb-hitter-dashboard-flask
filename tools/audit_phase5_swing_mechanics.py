"""Read-only final Phase 5 verification; independent source and SQL denominators.

Verifies historical 2024-2026 exported model cohort; checks the supplied source
CSV's exact identity/target/counts; reconstructs all frozen full-fit predictions;
checks season/side coverage vs 2025/2026 database; and independently aggregates
SQL pitch counts for sampled/all hitter-season records without changing data.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from collections import Counter

from sqlalchemy import select, func, case, and_

from app import create_app
from app.extensions import db
from app.models import Pitch, HitterSeason, Game
from app.services.hitter_stats import SWINGING_DESCRIPTIONS
from app.services.phase3_analysis import validate_filters
from app.services.phase5_queries import get_phase5_mechanics
from app.services.swing_mechanics import get_bundle, predict_full_fit, BUNDLE_PATH

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'data/swing_plus/Updated_Swing_Descriptive_Counts.csv'
NOTEBOOK=ROOT/'data/swing_plus/Swing_Models_GitHub_equivalent.ipynb'
DEFAULT_IDS=(592450,660271,669242,641355,607208,605141,596019,592178,664034,665742)


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def check_models(bundle):
    failures=[];profiles=bundle['profiles']
    raw=list(csv.DictReader(SOURCE.open(newline='',encoding='utf-8-sig')))
    input_rows={(int(r['year']),int(r['batter_id']),r['stand']):r for r in raw if int(r['year'])>=2024}
    observed=set();max_error=0
    for p in profiles:
        key=(p['season'],p['mlbam_id'],p['side'])
        if key in observed:failures.append({'error':'duplicate_model_identity','key':key})
        observed.add(key)
        row=input_rows.get(key)
        if row is None:failures.append({'error':'missing_original_source','key':key});continue
        for count in ('contact_rate_swings','contact_events','whiff_events','foul_tip_events','xwobacon_batted_balls'):
            if int(row[count])!=p['source'][count]:failures.append({'error':'count_mismatch','key':key,'column':count})
        for target,col in (('contact_rate','Contact_pct'),('xwobacon','xwOBAcon')):
            model=bundle['models'][target]
            reconstructed=predict_full_fit(model,p['features'],bundle['features'],target)
            recorded=p['scores'][target]['fitted_prediction']
            max_error=max(max_error,abs(reconstructed-recorded))
            if abs(reconstructed-recorded)>1e-9:
                failures.append({'error':'full_fit_prediction_mismatch','key':key,'target':target})
            if abs(float(row[col])-p['targets'][target])>1e-9:
                failures.append({'error':'observed_target_mismatch','key':key,'target':target})
        if len(failures)>25:break
    if len(input_rows)!=len(observed):failures.append({'error':'population_count','input':len(input_rows),'bundle':len(observed)})
    if sha(SOURCE)!=bundle['source']['csv_sha256']:failures.append({'error':'source_checksum'})
    if sha(NOTEBOOK)!=bundle['source']['notebook_sha256']:failures.append({'error':'notebook_checksum'})
    season_counts=Counter(p['season'] for p in profiles)
    if season_counts!={2024:512,2025:514,2026:522}:
        failures.append({'error':'cohort_size','counts':dict(season_counts)})
    return {'pass':not failures,'input_source_rows':len(input_rows),'exported_profiles':len(profiles),
            'season_side_rows':dict(sorted(season_counts.items())),
            'max_full_fit_error':max_error,'source_sha256':sha(SOURCE),
            'notebook_sha256':sha(NOTEBOOK),'model_sha256':sha(BUNDLE_PATH),
            'model_validation':{k:v['validation'] for k,v in bundle['models'].items()},'failures':failures}


def db_audit(all_db_hitters):
    bundle=get_bundle()
    raw=db.session.execute(select(HitterSeason.season,HitterSeason.mlb_id)
                           .where(HitterSeason.season.in_((2025,2026)))).all()
    existing={(int(y),int(p)) for y,p in raw}
    eligible={(p['season'],p['mlbam_id']) for p in bundle['profiles'] if p['season'] in (2025,2026)}
    missing=eligible-existing
    failures=[{'error':'model_hitter_absent_from_registry','season':y,'mlbam_id':p} for y,p in sorted(missing)[:25]]
    assert bundle['counts']['seasons']['2025']==514 and bundle['counts']['seasons']['2026']==522
    if all_db_hitters:targets=sorted(existing)
    else:targets=[(year,ident) for year,ident in sorted(existing) if ident in DEFAULT_IDS]
    if not targets:targets=sorted(existing)[:10]
    checked=0;filtered_tests=0;model_sample=0
    for year,player in targets:
        params=validate_filters(season=year)
        report=get_phase5_mechanics(player,year,params)
        if report is None:
            failures.append({'error':'missing_mechanics_endpoint_data','season':year,'mlbam_id':player});continue
        x=report['bat_tracking']['overall']
        # Independent SQL aggregate to expose schema mistakes and mislabeled swing fields.
        swing=(func.lower(Pitch.description).in_(list(SWINGING_DESCRIPTIONS)))
        speed=and_(swing,~func.lower(Pitch.description).in_(["missed_bunt","foul_bunt","bunt_foul_tip"]),Pitch.bat_speed.is_not(None),Pitch.bat_speed>0,Pitch.bat_speed<130)
        length=and_(swing,Pitch.swing_length.is_not(None),Pitch.swing_length>0,Pitch.swing_length<15)
        q=(select(func.count(Pitch.pitch_id),func.sum(case((swing,1),else_=0)),
                  func.sum(case((speed,1),else_=0)),func.sum(case((length,1),else_=0)))
           .join(Game,Game.game_pk==Pitch.game_pk)
           .where(Pitch.batter_id==player,Game.season==year))
        row=db.session.execute(q).one()
        got=(x['pitches'],x['swings'],x['metrics']['bat_speed']['measured'],x['metrics']['swing_len']['measured'])
        expected=tuple(int(z or 0) for z in row)
        if got!=expected:
            failures.append({'error':'SQL_count_mismatch','season':year,'mlbam_id':player,'api':got,'sql':expected})
        expected_model=any(p['season']==year and p['mlbam_id']==player for p in bundle['profiles'])
        displayed=report['published_swing_plus']['status']=='season_side_descriptive'
        if expected_model!=displayed:
            failures.append({'error':'model_eligibility_mismatch','season':year,'mlbam_id':player})
        if displayed:model_sample+=1
        # A narrower count filter must block model scores, even when all selected pitches match.
        if checked<12:
            filtered=get_phase5_mechanics(player,year,validate_filters(season=year,count='0-0'))
            if filtered['published_swing_plus']['profiles'] or filtered['published_swing_plus']['status']!='not_applicable_filtered_scope':
                failures.append({'error':'filtered_model_leakage','season':year,'mlbam_id':player})
            filtered_tests+=1
        checked+=1
        if len(failures)>25:break
    return {'db_hitter_seasons':len(existing),'model_eligible_hitter_seasons':len(eligible),
            'db_seasons_checked':checked,'model_eligible_checked':model_sample,
            'independent_sql_aggregates':checked,'filtered_scope_checks':filtered_tests,
            'failures':failures}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--all-db-hitters',action='store_true')
    parser.add_argument('--output',default='phase5_swing_audit.json')
    args=parser.parse_args()
    bundle=get_bundle()
    source=check_models(bundle)
    app=create_app()
    with app.app_context():database=db_audit(args.all_db_hitters)
    failures=source['failures']+database['failures']
    report={'status':'PHASE5_SWING_SOURCE_AND_DB_PASS' if not failures else 'PHASE5_REVIEW_REQUIRED',
            'source_and_export':source,'database':database,'failed':len(failures),'failures':failures[:25]}
    Path(args.output).write_text(json.dumps(report,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'status':report['status'],'source_profiles':source['exported_profiles'],
                      'db_hitter_seasons':database['db_hitter_seasons'],
                      'model_eligible_db_seasons':database['model_eligible_hitter_seasons'],
                      'db_seasons_checked':database['db_seasons_checked'],
                      'sql_denominator_checks':database['independent_sql_aggregates'],
                      'source_max_fit_error':source['max_full_fit_error'],
                      'failed':len(failures),'report':args.output},indent=2))
    if failures:raise SystemExit(1)

if __name__=='__main__':main()

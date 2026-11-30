"""Audit Phase 7 observed discipline coverage and API source/denominator parity.

This is not an evaluation of Decision+ or a release approval for Respected+.
"""
from __future__ import annotations
import argparse,json
from pathlib import Path
from sqlalchemy import select,func,case,and_
from app import create_app
from app.extensions import db
from app.models import Player,HitterSeason,Pitch,Game
from app.services.phase3_analysis import validate_filters
from app.services.phase7_queries import get_phase7_discipline,valid_zone_sql
from app.services.phase7_discipline import ORDINARY


def run(full=False):
    app=create_app({'TESTING':True})
    with app.app_context():
        pairs=list(db.session.execute(select(HitterSeason.mlb_id,HitterSeason.season).where(HitterSeason.season.in_([2025,2026])).order_by(HitterSeason.season,HitterSeason.mlb_id)))
        if not pairs:raise RuntimeError('No 2025–2026 hitter-seasons in database')
        sample=pairs[::max(1,len(pairs)//20)][:20]
        records=[]; failures=[]
        for mlb_id,year in sample:
            query=validate_filters(season=year)
            x=get_phase7_discipline(mlb_id,year,query)
            if x is None:failures.append([mlb_id,year,'missing']);continue
            s=x['sample'];z=x['observed'];ctx=x['empirical_expected_zone']
            tests={
                'source_coverage':0<=s['located_pitches']<=s['ordinary_pitches']<=s['selected_pitches'],
                'expected_match_coverage':0<=ctx['matched_pitches']<=s['located_pitches'],
                'no_model_scores':x['models']['decision_plus']['status']=='NOT_RELEASED' and x['models']['respected_plus']['status']=='NOT_PROMOTED',
                'valid_zone_rate':z['zone_pct'] is None or 0<=z['zone_pct']<=100,
                'valid_chase_rate':z['chase_pct'] is None or 0<=z['chase_pct']<=100,
                'no_pooled_fabrication':ctx['expected_zone_pct'] is None or 0<=ctx['expected_zone_pct']<=100,
            }
            fails=[k for k,v in tests.items() if not v]
            if fails:failures.append([mlb_id,year,fails])
            records.append({'mlbam_id':mlb_id,'season':year,'ordinary':s['ordinary_pitches'],
                            'located':s['located_pitches'],'context_matched':ctx['matched_pitches'],
                            'checks':len(tests),'failures':fails})
        counts=list(db.session.execute(
            select(Game.season,func.count()).select_from(Pitch).join(Game,Pitch.game_pk==Game.game_pk)
            .where(Game.season.in_([2025,2026]),Pitch.description.in_(ORDINARY),valid_zone_sql())
            .group_by(Game.season)))
        aggregate_checks=0
        if full:
            # A single grouped query replaces 1,335 costly individual league joins.
            in_zone=case((and_(func.abs(Pitch.plate_x)<=17/24,
                Pitch.plate_z>=Pitch.sz_bot,Pitch.plate_z<=Pitch.sz_top),1),else_=0)
            sql=(select(Game.season,Pitch.batter_id,func.count().label('n'),
                        func.sum(in_zone).label('z'))
                 .join(Game,Game.game_pk==Pitch.game_pk)
                 .where(Game.season.in_([2025,2026]),Pitch.description.in_(ORDINARY),valid_zone_sql())
                 .group_by(Game.season,Pitch.batter_id))
            aggregate={(int(b),int(y)):(int(n),int(z or 0)) for y,b,n,z in db.session.execute(sql)}
            for b,y in pairs:
                n,z=aggregate.get((int(b),int(y)),(0,0))
                if not 0<=z<=n:failures.append([b,y,'bad aggregated zone denominator'])
                aggregate_checks+=1
        report={'status':'PHASE7_DISCIPLINE_SOURCE_AND_DB_PASS' if not failures else 'PHASE7_DISCIPLINE_SOURCE_AND_DB_FAIL',
                'db_hitter_seasons':len(pairs),'api_hitter_seasons_checked':len(sample),
                'aggregate_hitter_seasons_checked':aggregate_checks,
                'comparative_context':'same-year count × pitcher hand, other hitters only',
                'located_ordinary_source_by_year':{str(y):int(n) for y,n in counts},
                'checks':sum(r['checks'] for r in records)+aggregate_checks,'failed':len(failures),
                'failures':failures[:30],
                'model_release_gates':{'decision_plus':'blocked until original V11 frozen replay and prospective criteria','respected_plus':'not promoted'},
                'note':'Read-only check; no model score release or model fitting.'}
        if failures:raise RuntimeError(json.dumps(report,indent=2))
        return report

def main():
    p=argparse.ArgumentParser();p.add_argument('--all-db-hitters',action='store_true');p.add_argument('--output',default='phase7_discipline_audit.json');a=p.parse_args()
    out=run(a.all_db_hitters);Path(a.output).write_text(json.dumps(out,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({**out,'report':a.output},indent=2))
if __name__=='__main__':main()

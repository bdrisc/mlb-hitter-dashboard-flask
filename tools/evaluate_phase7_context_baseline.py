"""Independent 2025→2026 rank-persistence challenge for a SIMPLE contextual zone reference.

This is NOT an implementation of Respected+'s cross-fitted logistic model.
It tests whether count × pitcher-hand adjustment beats raw zone avoidance in
rank persistence, using the same geometric zone and leave-hitter-out reference.
Requires the complete certified local database; read-only.
"""
from __future__ import annotations
import argparse,json,math,random
from collections import defaultdict
from pathlib import Path
from sqlalchemy import case,func,select
from app import create_app
from app.extensions import db
from app.models import Pitch,Game
from app.services.phase7_discipline import ORDINARY,ZONE_HALF_WIDTH
from app.services.phase7_queries import valid_zone_sql

MIN_PITCHES,MIN_PA,MIN_REFERENCE=300,75,100


def _ranks(values):
    order=sorted(range(len(values)),key=lambda i:values[i]);rank=[0.]*len(values)
    i=0
    while i<len(order):
        j=i+1
        while j<len(order) and values[order[j]]==values[order[i]]:j+=1
        score=(i+1+j)/2
        for k in range(i,j):rank[order[k]]=score
        i=j
    return rank


def spearman(x,y):
    if len(x)<3:return None
    a,b=_ranks(x),_ranks(y);m1=sum(a)/len(a);m2=sum(b)/len(b)
    n=sum((v-m1)*(w-m2) for v,w in zip(a,b))
    d1=sum((v-m1)**2 for v in a);d2=sum((v-m2)**2 for v in b)
    return n/math.sqrt(d1*d2) if d1 and d2 else None


def compare(data,draws=1200,seed=4242):
    # Each row: hitter, year, located sample count, PA, raw zone rate, exp-minus-obs.
    by={(r['year'],r['batter']):r for r in data}
    ids=sorted(set(b for _,b in by))
    matched=[]
    for id in ids:
        x,y=by.get((2025,id)),by.get((2026,id))
        if x and y and all(q['located']>=MIN_PITCHES and q['pa']>=MIN_PA and q['context_coverage']>=.9 for q in (x,y)):
            matched.append((x,y))
    if len(matched)<25:return {'status':'INSUFFICIENT_MATCHED_HITTERS','n':len(matched)}
    # In all comparisons, the 2025 predictors are evaluated against the same 2026 target.
    raw=[-x['zone_pct'] for x,_ in matched]
    adjusted=[x['context_gap_pp'] for x,_ in matched]
    target=[y['context_gap_pp'] for _,y in matched]
    future_raw=[-y['zone_pct'] for _,y in matched]
    main={'raw_zone':spearman(raw,target),'simple_context':spearman(adjusted,target)}
    secondary={'raw_zone':spearman(raw,future_raw),'simple_context':spearman(adjusted,future_raw)}
    delta=main['simple_context']-main['raw_zone']
    rng=random.Random(seed);diff=[]
    for _ in range(draws):
        ids_drawn=[rng.randrange(len(matched)) for _ in range(len(matched))]
        a=spearman([adjusted[i] for i in ids_drawn],[target[i] for i in ids_drawn])
        b=spearman([raw[i] for i in ids_drawn],[target[i] for i in ids_drawn])
        if a is not None and b is not None:diff.append(a-b)
    diff.sort()
    def q(p):
        idx=(len(diff)-1)*p;lo=int(idx);hi=min(lo+1,len(diff)-1)
        return diff[lo]*(hi-idx)+diff[hi]*(idx-lo)
    lo,hi=q(.025),q(.975)
    practical=float(delta)>=.03 and lo>0
    return {'status':'PHASE7_SIMPLE_CONTEXT_PERSISTENCE_RESEARCH_ONLY','matched_hitters':len(matched),
            'qualification':{'min_located_pitches_per_season':MIN_PITCHES,'min_pa_per_season':MIN_PA,'min_context_coverage':.9},
            'primary_2026_context_gap_target':{k:round(v,5) for k,v in main.items()},
            'paired_difference_spearman_context_minus_raw':round(delta,5),
            'paired_bootstrap_95_ci':[round(lo,5),round(hi,5)],
            'sensitivity_2026_raw_zone_target':{k:round(v,5) for k,v in secondary.items()},
            'precommitted_practical_margin_spearman':.03,
            'simple_baseline_incremental_gate':bool(practical),
            'respected_plus_promoted':False,
            'note':('Context adjustment here is leave-one-hitter-out same-season count × pitcher-hand pooling, NOT the original Respected+ logistic model. '
                    'Single 2025→2026 transition, hitter-cluster resampling, no independent model-fit uncertainty; a positive result cannot promote Respected+.')}


def calculate():
    app=create_app({'TESTING':True})
    with app.app_context():
        zone=case(((func.abs(Pitch.plate_x)<=ZONE_HALF_WIDTH)&
                   (Pitch.plate_z>=Pitch.sz_bot)&(Pitch.plate_z<=Pitch.sz_top),1),else_=0)
        q=(select(Game.season,Pitch.batter_id,Pitch.balls,Pitch.strikes,Pitch.pitcher_throws,
                  func.count().label('n'),func.sum(zone).label('z'))
           .join(Game,Game.game_pk==Pitch.game_pk)
           .where(Game.season.in_([2025,2026]),Pitch.description.in_(ORDINARY),
                  Pitch.pitcher_throws.in_(['R','L']),valid_zone_sql())
           .group_by(Game.season,Pitch.batter_id,Pitch.balls,Pitch.strikes,Pitch.pitcher_throws))
        groups=list(db.session.execute(q))
        totals=defaultdict(lambda:[0,0]); hitters=defaultdict(list)
        for year,bat,balls,strikes,hand,n,z in groups:
            k=(int(year),int(balls),int(strikes),str(hand))
            totals[k][0]+=int(n);totals[k][1]+=int(z)
            hitters[int(year),int(bat)].append((k,int(n),int(z)))
        # PA sample uses unique game+atbat key.  Formula is collision-free
        # under a separately enforced at_bat_number 0..999 check.
        max_ab=db.session.execute(select(func.max(Pitch.at_bat_number))).scalar_one()
        if max_ab is None or max_ab>=1000 or max_ab<0:
            raise ValueError('At-bat key encoding unsupported; distinct game/AB key needs adjustment')
        pa_q=(select(Game.season,Pitch.batter_id,
               func.count(func.distinct(Pitch.game_pk*1000+Pitch.at_bat_number)))
              .join(Game,Game.game_pk==Pitch.game_pk)
              .where(Game.season.in_([2025,2026]),Pitch.description.in_(ORDINARY))
              .group_by(Game.season,Pitch.batter_id))
        pas={(int(y),int(b)):int(p) for y,b,p in db.session.execute(pa_q)}
        rows=[]
        for (year,bat),chunks in hitters.items():
            n=sum(c[1] for c in chunks);z=sum(c[2] for c in chunks)
            exp=matched=matched_z=0.
            for key,nk,zk in chunks:
                ref_n=totals[key][0]-nk;ref_z=totals[key][1]-zk
                if ref_n<MIN_REFERENCE:continue
                exp+=nk*ref_z/ref_n;matched+=nk;matched_z+=zk
            rows.append({'year':year,'batter':bat,'located':n,'pa':pas.get((year,bat),0),
                         'zone_pct':100*z/n if n else None,
                         'context_gap_pp':100*(exp-matched_z)/matched if matched else None,
                         'context_coverage':matched/n if n else 0})
    return rows


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',default='phase7_context_persistence.json');p.add_argument('--bootstrap',type=int,default=1200);a=p.parse_args()
    if not 200<=a.bootstrap<=5000:raise ValueError('--bootstrap must be 200–5000')
    rows=calculate();report=compare(rows,draws=a.bootstrap)
    report['qualified_research_hitter_seasons']=len(rows)
    Path(a.output).write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({**report,'report':a.output},indent=2))
if __name__=='__main__':main()

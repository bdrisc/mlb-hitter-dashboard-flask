"""Phase 7: observed plate discipline and a non-model empirical zone reference.

This module deliberately DOES NOT implement Decision+ or Respected+.  Their score
release gates are separate.  The reference is a leave-one-hitter-out, same-year
league rate conditional on count BEFORE pitch and pitcher handedness.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from math import isfinite
from random import Random

from app.services.phase3_analysis import _selected, bucket_key, bucket_available

ZONE_HALF_WIDTH = 17 / 24
ORDINARY = frozenset({
    'swinging_strike', 'swinging_strike_blocked', 'foul', 'foul_tip',
    'hit_into_play', 'hit_into_play_no_out', 'hit_into_play_score',
    'ball', 'blocked_ball', 'called_strike', 'hit_by_pitch'
})
MIN_REFERENCE_PITCHES = 100
MIN_INTERVAL_PITCHES = 300
MIN_INTERVAL_GAMES = 20
MIN_INTERVAL_REFERENCE_SHARE = .9


def number(value):
    try:
        v = float(value)
        return v if isfinite(v) else None
    except (TypeError, ValueError, OverflowError):
        return None


def eligible(row):
    return str(row.get('description') or '').strip().lower() in ORDINARY and (
        row.get('balls') in (0, 1, 2, 3) and row.get('strikes') in (0, 1, 2))


def location(row):
    vals=[number(row.get(c)) for c in ('plate_x', 'plate_z', 'sz_top', 'sz_bot')]
    if any(v is None for v in vals): return None
    x,z,top,bot=vals
    if not (0 <= bot <= 5 and 1 <= top <= 7 and top > bot): return None
    inside=abs(x)<=ZONE_HALF_WIDTH and bot<=z<=top
    center=(bot+top)/2; half=(top-bot)/2
    heart=abs(x)<=ZONE_HALF_WIDTH*2/3 and abs(z-center)<=half*2/3
    return inside, heart


def reference_key(row):
    hand = str(row.get('pitcher_throws') or '').upper()
    if hand not in ('R','L'): return None
    return (int(row['balls']),int(row['strikes']),hand)


def percent(n,d):
    return round(100*n/d,3) if d else None


def _quantile(values, q):
    values=sorted(values)
    if not values:return None
    index=(len(values)-1)*q
    low=int(index); high=min(low+1,len(values)-1)
    return values[low]*(1-(index-low))+values[high]*(index-low)


def cluster_interval(games, *, seed, draws=400):
    """Fixed-reference, game-cluster CI for expected minus actual in percentage points.

    Omits uncertainty in fitting league reference and cross-game dependence.
    """
    if len(games)<MIN_INTERVAL_GAMES:return None
    values=list(games.values()); k=len(values); rng=Random(seed)
    out=[]
    for _ in range(draws):
        sample=(values[rng.randrange(k)] for _ in range(k))
        total=expected=actual=0.
        for n,e,a in sample:total+=n;expected+=e;actual+=a
        if total:out.append(100*(expected-actual)/total)
    return [round(_quantile(out,.025),3),round(_quantile(out,.975),3)] if out else None


def score_rows(rows, reference, *, season, mlbam_id, filters):
    """Pure implementation: reference counts EXCLUDE this MLBAM hitter entirely."""
    base=[r for r in rows if _selected(r,filters)]
    if filters['bucket'] is not None:
        if not bucket_available(rows,base,filters):
            raise ValueError('Unknown or unavailable selected pitch group')
        base=[r for r in base if bucket_key(r,filters['group_by'])==filters['bucket']]
    all_ordinary=[r for r in base if eligible(r)]
    located=[]; contexts=defaultdict(lambda:{'n':0,'zone':0,'heart':0,'swings':0,'outside':0,'chases':0,'inside_swings':0,'takes':0,'called':0,
                                          'expected':0.,'expected_n':0,'game':defaultdict(lambda:[0,0.,0])})
    counts=defaultdict(lambda:{'pitches':0,'located':0,'zone':0,'swings':0,'chase':0,'outside':0,'expected_n':0,'expected_sum':0.,'expected_observed':0})
    month=defaultdict(lambda:{'located':0,'zone':0,'chases':0,'outside':0})
    summary={'pitches':len(base),'eligible':len(all_ordinary),'located':0,'zone':0,'heart':0,'swings':0,
             'inside_swings':0,'outside':0,'chases':0,'called_takes':0,'takes':0,
             'expected_n':0,'expected':0.,'reference_n':0}
    games=defaultdict(lambda:[0,0.,0])
    for r in all_ordinary:
        ct=f"{r['balls']}-{r['strikes']}"; counts[ct]['pitches']+=1
        loc=location(r)
        if loc is None:continue
        inside,heart=loc; summary['located']+=1;summary['zone']+=inside;summary['heart']+=heart
        if r.get('is_swing'):summary['swings']+=1
        else:summary['takes']+=1
        if inside and r.get('is_swing'):summary['inside_swings']+=1
        if not inside:
            summary['outside']+=1
            if r.get('is_swing'):summary['chases']+=1
        if not r.get('is_swing') and str(r.get('description') or '').lower()=='called_strike':summary['called_takes']+=1
        counts[ct]['located']+=1;counts[ct]['zone']+=inside
        if r.get('is_swing'):counts[ct]['swings']+=1
        if not inside:
            counts[ct]['outside']+=1
            if r.get('is_swing'):counts[ct]['chase']+=1
        d=r.get('game_date')
        if isinstance(d,date): d=d.isoformat()
        if isinstance(d,str) and len(d)>=7:
            m=d[:7];month[m]['located']+=1;month[m]['zone']+=inside
            if not inside:
                month[m]['outside']+=1
                if r.get('is_swing'):month[m]['chases']+=1
        key=reference_key(r)
        reference_row=reference.get(key) if key is not None else None
        if reference_row is None:continue
        ref_n,ref_z=reference_row
        if ref_n<MIN_REFERENCE_PITCHES:continue
        rate=ref_z/ref_n
        summary['expected_n']+=1;summary['expected']+=rate
        summary['reference_n']+=ref_n
        counts[ct]['expected_n']+=1;counts[ct]['expected_sum']+=rate;counts[ct]['expected_observed']+=int(inside)
        game=r.get('game_pk')
        if game is not None:
            obj=games[game];obj[0]+=1;obj[1]+=rate;obj[2]+=int(inside)
    n=summary['located'];nr=summary['expected_n']
    ci=(cluster_interval(games,seed=42+int(season)+int(mlbam_id))
        if nr>=MIN_INTERVAL_PITCHES and nr/n>=MIN_INTERVAL_REFERENCE_SHARE and len(games)>=MIN_INTERVAL_GAMES else None)
    # The observed rate for the gap uses EXACTLY the same rows as the expected reference.
    matched_obs=sum(v[2] for v in games.values())
    gap=percent(summary['expected']-matched_obs,nr)
    context={
        'status':'same_season_empirical_context_not_respected_plus',
        'conditioning':['pre-pitch balls','pre-pitch strikes','pitcher handedness'],
        'leave_hitter_out':True,
        'matched_pitches':nr,'located_pitches':n,
        'coverage_pct':percent(nr,n),
        'observed_zone_pct_matched':percent(matched_obs,nr),
        'expected_zone_pct':percent(summary['expected'],nr),
        'expected_minus_observed_pp':gap,
        'approx_95_ci_pp':ci,
        'reference_min_pitches_per_cell':MIN_REFERENCE_PITCHES,
        'note':('Same-season league contextual reference excludes this hitter. Positive gaps mean fewer geometrically in-zone pitches than expected for the observed counts and pitcher hands; '
                'not an estimate of intimidation or pitcher intent. Game bootstrap holds the reference fixed; intervals omit reference-model uncertainty.')
    }
    by_count=[]
    for b in range(4):
        for s in range(3):
            item=counts.get(f'{b}-{s}')
            if not item or not item['pitches']:continue
            by_count.append({'count':f'{b}-{s}','pitches':item['pitches'],'located':item['located'],
                'zone_pct':percent(item['zone'],item['located']),
                'expected_zone_pct_matched':percent(item['expected_sum'],item['expected_n']),
                'context_gap_pp':percent(item['expected_sum']-item['expected_observed'],item['expected_n']),
                'reference_matched':item['expected_n'],
                'swing_pct_tracked':percent(item['swings'],item['located']),
                'chase_pct_tracked':percent(item['chase'],item['outside']),
                'outside_pitches':item['outside']})
    trend=[]
    for key in sorted(month):
        x=month[key]
        trend.append({'month':key,'located':x['located'],'zone_pct':percent(x['zone'],x['located']),
                      'chase_pct':percent(x['chases'],x['outside']),'outside_pitches':x['outside']})
    return {
        'status':'research_descriptive_only','season':season,'mlbam_id':int(mlbam_id),
        'filters':{k:(v.isoformat() if isinstance(v,date) else v) for k,v in filters.items()},
        'sample':{'selected_pitches':len(base),'ordinary_pitches':summary['eligible'],
                  'located_pitches':n,'location_coverage_pct':percent(n,summary['eligible']),
                  'outside_pitches':summary['outside']},
        'observed':{'zone_pct':percent(summary['zone'],n),'heart_pct':percent(summary['heart'],n),
                    'chase_pct':percent(summary['chases'],summary['outside']),
                    'swing_pct_tracked':percent(summary['swings'],n),
                    'zone_swing_pct':percent(summary['inside_swings'],summary['zone']),
                    'takes':summary['takes'],'called_strike_takes':summary['called_takes'],
                    'chases':summary['chases'],'outside_pitches':summary['outside']},
        'empirical_expected_zone':context,
        'by_count':by_count,'monthly':trend,
        'models':{
            'decision_plus':{'status':'NOT_RELEASED','reason':'Frozen V11 protocol/bundle and independent 2026 temporal-replay checks have not been certified in this dashboard. 2027 holdout has not occurred.'},
            'respected_plus':{'status':'NOT_PROMOTED','reason':'Original 2025–2026 persistence study did not show incremental ranking value over raw Zone%; no Respected+ index is published here.'}
        },
        'notes':{
            'zone_definition':'Ball center within ±17/24 ft of plate center and between Statcast sz_bot and sz_top; not a called strike zone.',
            'heart_definition':'Inner two-thirds of geometric zone width and height; not official Baseball Savant attack-zone definition.',
            'chase_definition':'Swing on a physically tracked pitch outside the rectangular zone; missing locations excluded.',
            'filter_scope':'Observed and contextual rates use selected pitcher/date/count/group filters. League reference uses the whole selected season, never a future forecast.',
            'decision_interpretation':'Observed swing/take choices are descriptive, not independent estimates of optimal decisions.'
        }
    }

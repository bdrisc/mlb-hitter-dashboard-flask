"""Phase 5 same-season descriptive cSwing+/dSwing+ and filtered bat tracking.

Never silently attribute a season/side out-of-fold model score to a pitch, count,
platoon or date selection. Only measured Statcast swing fields are aggregated.
Model coefficients are *frozen, verified* exports of the user's supplied notebook.
"""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
from math import ceil, isfinite
from pathlib import Path
import hashlib
import json
import statistics

from app.services.phase3_analysis import _selected, bucket_key, bucket_available
from app.services.hitter_stats import SWINGING_DESCRIPTIONS
from app.services.competitive_swings import annotate_competitive, competitive_swings

BUNDLE_PATH = Path(__file__).resolve().parents[2] / 'data' / 'swing_plus' / 'descriptive_v1.json'
FEATURE_NAMES = {
    'bat_speed':'Bat Speed (mph)', 'tilt':'Swing Path Tilt (°)',
    'attack_angle':'Attack Angle (°)', 'swing_len':'Swing Length (ft)',
    'contact_y':'Contact Position Y (in)', 'contact_x':'Contact Position X (in)',
    'attack_direction':'Attack Direction (°)', 'side_enc':'Batting Side',
}
ANGLE_FIELDS = ('attack_angle','tilt','swing_path_tilt','attack_direction')
ADVANCED_FIELDS = ('attack_angle','tilt','attack_direction','contact_x','contact_y')
TRACKING_FIELDS = {
    'bat_speed':'bat_speed','swing_len':'swing_length','attack_angle':'attack_angle',
    'tilt':'swing_path_tilt','attack_direction':'attack_direction',
    'contact_x':'intercept_ball_minus_batter_pos_x_inches',
    'contact_y':'intercept_ball_minus_batter_pos_y_inches',
}


def num(value, lower=None, upper=None):
    if value is None or isinstance(value,bool): return None
    try: val=float(value)
    except (TypeError,ValueError,OverflowError):return None
    if not isfinite(val) or (lower is not None and val <= lower) or (upper is not None and val >= upper):return None
    return val


def measured(feature, value):
    if feature == 'bat_speed':return num(value,0,130)
    if feature == 'swing_len':return num(value,0,15)
    if feature in ANGLE_FIELDS:return num(value,-181,181)
    if feature in ('contact_x','contact_y'):return num(value,-200,200)
    return num(value)


def mean(values):return round(statistics.fmean(values),4) if values else None


def _summary(rows):
    swings=[r for r in rows if str(r.get('description') or '').lower() in SWINGING_DESCRIPTIONS]
    measurements={field:[] for field in TRACKING_FIELDS}
    for row in swings:
        for field,key in TRACKING_FIELDS.items():
            v=measured(field,row.get(key))
            if v is not None:measurements[field].append(v)
    measured_speed, competitive=competitive_swings(swings)
    speed=[v for _,v in competitive]
    lengths=[v for row,_ in competitive if (v:=measured('swing_len',row.get('swing_length'))) is not None]
    fields={name:{'value':mean(values),'measured':len(values),'swings':len(swings),
                  'coverage':round(len(values)/len(swings),6) if swings else None}
            for name,values in measurements.items()}
    for name in ADVANCED_FIELDS:
        values=[v for row,_ in competitive if (v:=measured(name,row.get(TRACKING_FIELDS[name]))) is not None]
        fields[name].update(value=mean(values), included=len(values),
                            population='measured_competitive_swings',
                            competitive_coverage=round(len(values)/len(competitive),6) if competitive else None)
    fields['bat_speed']={'value':mean(speed),'measured':len(measured_speed),'included':len(speed),
                        'swings':len(swings),'coverage':round(len(measured_speed)/len(swings),6) if swings else None}
    fields['swing_len']={'value':mean(lengths),'measured':len(measurements['swing_len']),'included':len(lengths),
                        'swings':len(swings),'coverage':round(len(measurements['swing_len'])/len(swings),6) if swings else None}
    # Preserve legacy field for API consumers; this remains literally the top 90% only.
    ranked=sorted((v for _,v in measured_speed),reverse=True)
    top=ranked[:ceil(len(ranked)*.9)]
    fields['top90_bat_speed']={'value':mean(top),'measured':len(ranked),'included':len(top),
                               'swings':len(swings),'coverage':round(len(ranked)/len(swings),6) if swings else None}
    return {'pitches':len(rows),'swings':len(swings),'competitive_swings':len(speed),'metrics':fields}


def tracked_profile(rows, season):
    filtered=annotate_competitive(rows)
    monthly=defaultdict(list); hands=defaultdict(list); sides=defaultdict(list)
    for row in filtered:
        d=row.get('game_date')
        if d: monthly[str(d)[:7]].append(row)
        if row.get('pitcher_throws') in ('L','R'): hands[row['pitcher_throws']].append(row)
        if row.get('batter_side') in ('L','R'):sides[row['batter_side']].append(row)
    return {'overall':_summary(filtered),
            'monthly':[{'month':month,**_summary(monthly[month])} for month in sorted(monthly)],
            'vs_pitcher_hand':{hand:_summary(hands[hand]) for hand in ('R','L')},
            'batting_side':{hand:_summary(sides[hand]) for hand in ('R','L')},
            'scope':'hitter-season competitive eligibility fixed before pitch/date/count filters for speed, length and advanced mechanics; metric-specific measured competitive swings; no imputation'}


@lru_cache(maxsize=1)
def get_bundle():
    if not BUNDLE_PATH.is_file():raise FileNotFoundError('Verified Swing+ model bundle not installed')
    bundle=json.loads(BUNDLE_PATH.read_text(encoding='utf-8'))
    if bundle.get('schema')!='phase5_descriptive_swing_plus_v1' or bundle['counts']['profiles']!=1548:
        raise ValueError('Unexpected Swing+ model bundle schema or cohort')
    if set(bundle['models'])!={'contact_rate','xwobacon'}:
        raise ValueError('Unexpected Swing+ targets')
    if bundle['features']!=['bat_speed','tilt','attack_angle','swing_len','contact_y','attack_direction','side_enc','contact_x']:
        raise ValueError('Unexpected Swing+ predictor order')
    if bundle['source']['contact_definition']!='foul tips count as whiffs':
        raise ValueError('Incompatible contact definition')
    return bundle


@lru_cache(maxsize=1)
def profile_lookup():
    result=defaultdict(list)
    for row in get_bundle()['profiles']:
        result[(int(row['mlbam_id']),int(row['season']))].append(row)
    return result


def _percentile(value, all_values):
    # Midrank empirical percentile, which handles ties.
    if value is None or not all_values:return None
    n=len(all_values)
    return round(100*(sum(v<value for v in all_values)+.5*sum(v==value for v in all_values))/n,1)


def model_profiles(mlbam_id,season,side=None):
    bundle=get_bundle()
    matched=profile_lookup().get((mlbam_id,season),[])
    if side: matched=[r for r in matched if r['side']==side]
    result=[]
    for r in matched:
        scores={}
        for target in ('contact_rate','xwobacon'):
            s=r['scores'][target]
            if s is None:continue
            peers=[p['scores'][target]['oof_plus'] for p in bundle['profiles']
                   if p['season']==season and p['side']==r['side'] and p['scores'].get(target)]
            terms=s['fitted_contributions']
            base=s['fitted_base']
            assert abs(base+sum(terms.values())-s['fitted_prediction'])<1e-7
            scores[target]={
                'oof_plus':round(s['oof_plus'],2),
                'oof_prediction':round(s['oof_prediction'],5),
                'observed':r['targets'][target],
                'peer_percentile':_percentile(s['oof_plus'],peers),
                'peer_rows':len(peers),
                'fitted_plus':round(s['fitted_plus'],2),
                'fitted_prediction':round(s['fitted_prediction'],5),
                'fitted_base':round(base,8),
                'fitted_contributions':{k:round(v,8) for k,v in terms.items()},
                'full_fit_note':'In-sample full-data coefficients for explanation, not OOF score decomposition',
            }
        result.append({'mlbam_id':mlbam_id,'season':season,'side':r['side'],
                       'name':r['name'],'tracking_coverage':r['source']['tracking_coverage'],
                       'sample':r['source'],'features':r['features'],'scores':scores})
    return result


def model_scope_allowed(filters):
    # Explicit batting-side selection matches a season/side model row.
    # All other filters would inappropriately attribute full-season model scores.
    for k in ('pitcher_hand','count','zones','date_from','date_to','bucket','team','opponent','home_away'):
        if filters.get(k) is not None: return False
    return True


def create_mechanics(rows,mlbam_id,season,filters):
    rows=annotate_competitive(rows)
    base=[r for r in rows if _selected(r,filters)]
    if filters['bucket'] is not None:
        if not bucket_available(rows,base,filters):raise ValueError('Unknown pitch group for selected sample')
        base=[r for r in base if bucket_key(r,filters['group_by'])==filters['bucket']]
    full_scope=model_scope_allowed(filters)
    profiles=model_profiles(mlbam_id,season,filters.get('batter_side')) if full_scope else []
    status=('season_side_descriptive' if profiles else 'no_eligible_model_profile') if full_scope else 'not_applicable_filtered_scope'
    note=('2024–2026 same-season descriptive model, player-held-out CV scores. '
          'Full-fit feature contributions describe a different fit. Not causal or future forecasts.'
          if profiles else
          ('No eligible full-season batting-side tracking profile in the model training cohort.'
           if full_scope else
           'Full-season, batting-side model scores cannot be attributed to pitcher/zone/count/pitch/date/team filters.'))
    return {
        'season':season,'mlbam_id':mlbam_id,'scope':filters,
        'bat_tracking':tracked_profile(base,season),
        'published_swing_plus':{
            'status':status,'profiles':profiles,'note':note,
            'validation':{k:v['validation'] for k,v in get_bundle()['models'].items()},
        },
        'feature_labels':FEATURE_NAMES,
    }


def predict_full_fit(model,values,features,target):
    x=[]
    for key,median,mu,scale,coef in zip(features,model['imputer_medians'],model['standardize_mean'],model['standardize_scale'],model['coefficients']):
        raw=values.get(key)
        v=median if raw is None else float(raw)
        if scale==0:raise ValueError('Invalid frozen model scaler')
        x.append((v-mu)/scale*coef)
    pred=model['intercept']+sum(x)
    return max(0,min(1,pred)) if target=='contact_rate' else max(0,pred)


def simulate(mlbam_id,season,side,changes):
    if side not in ('L','R'):raise ValueError('Choose a left or right batting-side model profile')
    if not isinstance(changes,dict) or not changes or len(changes)>3:
        raise ValueError('Provide one to three mechanical changes')
    bundle=get_bundle()
    allowed=set(bundle['features'])-{'side_enc'}
    if set(changes)-allowed:raise ValueError('Changes must be to the verified mechanical inputs')
    match=[p for p in profile_lookup().get((mlbam_id,season),[]) if p['side']==side]
    if len(match)!=1:raise ValueError('No eligible full-season swing model profile for player/side')
    base=dict(match[0]['features']);adjusted=base.copy();warnings=[]
    for field,delta in changes.items():
        v=num(delta)
        if v is None or abs(v)>20:raise ValueError(f'Invalid scenario change: {field}')
        prior=num(base[field])
        if prior is None:raise ValueError(f'Source tracking measurement missing for {field}')
        after=prior+v
        bounds=bundle['models']['contact_rate']['observed_bounds'][field]
        if not bounds['minimum']<=after<=bounds['maximum']:
            raise ValueError(f'{field} outside observed training range')
        if not bounds['p02']<=after<=bounds['p98']:
            warnings.append(f'{field} is outside the central 96% of training observations')
        adjusted[field]=after
    outputs={}
    for target in ('contact_rate','xwobacon'):
        m=bundle['models'][target]
        before=predict_full_fit(m,base,bundle['features'],target)
        after=predict_full_fit(m,adjusted,bundle['features'],target)
        ref=m['reference_by_season'][str(season)]
        plus=lambda val:100+10*(val-ref['mean'])/ref['std']
        outputs[target]={'before':round(before,6),'after':round(after,6),
                         'delta':round(after-before,6),'before_plus':round(plus(before),3),
                         'after_plus':round(plus(after),3), 'delta_plus':round(plus(after)-plus(before),3)}
    return {'status':'hypothetical_noncausal','season':season,'mlbam_id':mlbam_id,'side':side,
            'changes':changes,'results':outputs,'warnings':warnings,
            'note':'Hypothetical full-fit model response from holding all other features constant. Not a predicted effect of changing a swing.'}

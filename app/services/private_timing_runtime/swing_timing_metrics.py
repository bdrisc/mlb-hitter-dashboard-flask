"""Private, retrospective contact-position and two-strike research.

Depth is a contact-position proxy, not a direct measurement of swing timing.
Fair-contact references are not optimal-contact prescriptions.
"""
from __future__ import annotations
import math
import numpy as np
import pandas as pd

DEPTH = 'intercept_ball_minus_batter_pos_y_inches'
MIN_PEERS = 50
MIN_PERSONAL = 30
MIN_DISPLAY = 20
MIN_HEAT = 20
SHRINK = 50
ZONES = [1,2,3,4,5,6,7,8,9,11,12,13,14]
COLUMNS = ('batter_id','game_pk','at_bat_number','pitch_number','batter_side',
           'pitcher_throws','pitch_type','description','events','strikes','zone',
           'release_speed','is_swing','is_contact','is_whiff','is_bbe','bat_speed',
           'swing_length','launch_speed','estimated_woba_using_speedangle',DEPTH)
NAMES = {'FF':'Four-seam','SI':'Sinker','FC':'Cutter','SL':'Slider','ST':'Sweeper',
         'CU':'Curveball','KC':'Knuckle curve','CH':'Changeup','FS':'Splitter',
         'SV':'Slurve','FA':'Fastball','FT':'Two-seam','FO':'Forkball','KN':'Knuckleball'}


# These group keys are separate from Statcast pitch codes. Unknown/rare types
# stay in Other; all-pitch pools include them rather than dropping observations.
HEAT_GROUP_LABELS = {'ALL':'All pitch types','FAM_FAST':'Fastballs','FAM_BREAK':'Breaking balls',
                     'FAM_OFF':'Offspeed','FAM_OTHER':'Other pitches'}
HEAT_FAMILIES = {**{p:'FAM_FAST' for p in ('FF','SI','FC','FA','FT')},
                 **{p:'FAM_BREAK' for p in ('SL','ST','CU','KC','SV','CS','SC')},
                 **{p:'FAM_OFF' for p in ('CH','FS','FO')}}


def heat_family(pitches):
    return pitches.map(HEAT_FAMILIES).fillna('FAM_OTHER')


def number(x, digits=2):
    return round(float(x), digits) if pd.notna(x) and math.isfinite(float(x)) else None


def rate(n, d):
    return number(100*n/d, 1) if d else None


def avg(s, minimum=1):
    return number(s.mean()) if s.notna().sum() >= minimum else None


def prep(raw):
    missing = sorted(set(COLUMNS)-set(raw.columns))
    if missing:
        raise ValueError('Missing database fields: '+', '.join(missing))
    d = raw[list(COLUMNS)].copy()
    keys=['game_pk','at_bat_number','pitch_number']
    if d[keys].isna().any().any() or d.duplicated(keys).any():
        raise ValueError('Null or duplicate physical pitch key')
    for k in ('is_swing','is_contact','is_whiff','is_bbe'):
        if d[k].isna().any() or not d[k].isin([True,False,0,1]).all():
            raise ValueError(f'Invalid {k} flags')
        d[k]=d[k].astype(bool)
    for k in (DEPTH,'bat_speed','swing_length','launch_speed','release_speed','zone','strikes','estimated_woba_using_speedangle'):
        d[k]=pd.to_numeric(d[k],errors='coerce').replace([np.inf,-np.inf],np.nan)
    desc=d.description.fillna('').str.lower()
    ev=d.events.fillna('').str.lower()
    d['bunt']=desc.str.contains('bunt') | ev.str.contains('bunt')
    d['swing']=d.is_swing & ~d.bunt
    d['contact']=d.is_contact & d.swing
    d['whiff']=d.is_whiff & d.swing
    # The repository classifies foul tips as whiffs, not successful contact.
    # Use explicit descriptions to distinguish fair balls from ordinary fouls;
    # is_bbe alone may also be true on rows with a populated bb_type.
    d['fair']=d.contact & desc.isin(['hit_into_play','hit_into_play_no_out','hit_into_play_score'])
    d['foul']=d.contact & desc.eq('foul')
    d['tip']=d.swing & desc.eq('foul_tip')
    d['survival_foul']=d.foul & ev.eq('')
    # Exclude unknown contact descriptions from the reference, not the audit.
    d['kind']=np.select([d.fair,d.foul,d.tip,d.contact,d.whiff,d.swing],
                        ['fair','foul','foul_tip','other_contact','whiff','other_swing'],default='take')
    d['depth']=d[DEPTH].where((d.fair | d.foul) & d[DEPTH].between(-20,100))
    # Same local approximation as app/services/competitive_swings.py:
    # full hitter-season rank, ceil(90%), inclusive boundary ties, hard-hit exception.
    # Keep ordinary swing/contact populations intact; eligibility affects mechanics only.
    d['raw_speed']=d.bat_speed.where(d.swing & d.bat_speed.between(10,110))
    d['raw_length']=d.swing_length.where(d.swing & d.swing_length.between(0.1,15))
    # Use the dashboard helper's exact swing description population, independent
    # of the contact analysis flags. Raw research fields retain V2.4 definitions.
    mechanics=desc.isin(['swinging_strike','swinging_strike_blocked','foul','foul_tip',
                        'hit_into_play','hit_into_play_no_out','hit_into_play_score','swinging_pitchout'])
    measured_speed=d.bat_speed.where(mechanics & d.bat_speed.gt(0) & d.bat_speed.lt(130))
    measured_length=d.swing_length.where(mechanics & d.swing_length.gt(0) & d.swing_length.lt(15))
    g=measured_speed.groupby(d.batter_id,observed=True)
    ranks=g.rank(method='min',ascending=False)
    cutoff=np.ceil(g.transform('count')*.9)
    hard_hit=(d.is_bbe | desc.isin(['hit_into_play','hit_into_play_no_out','hit_into_play_score'])) & d.launch_speed.ge(90) & d.launch_speed.lt(131) & measured_speed.ge(60)
    d['competitive']=measured_speed.notna() & (ranks.le(cutoff) | hard_hit)
    d['speed']=measured_speed.where(d.competitive)
    d['length']=measured_length.where(d.competitive)
    d['two']=d.strikes.eq(2)
    d['in_zone']=d.zone.isin(range(1,10))
    d['out_zone']=d.zone.isin([11,12,13,14]) & ~d.bunt
    d['xwoba_con']=d.estimated_woba_using_speedangle.where(d.fair)
    d['velo_band']=np.floor(d.release_speed.where(d.release_speed.between(40,110))/5)
    return d


def add_reference(d):
    """Use other hitters' fair contacts, then other games for hitter-side offset.

    No target contact depth enters its own reference. The league reference is
    retrospective and uses same-season peers (not a live forecast).
    """
    eligible=d.depth.notna() & d.kind.isin(['fair','foul','foul_tip']) & d.zone.isin(ZONES) & d.batter_side.isin(['L','R']) & d.pitcher_throws.isin(['L','R']) & d.pitch_type.notna() & d.velo_band.notna()
    a=d.loc[eligible,['batter_id','game_pk','batter_side','pitcher_throws','pitch_type','zone','velo_band','two','depth','fair']].copy()
    a['fair_depth']=a.depth.where(a.fair)
    a['peer']=np.nan
    a['peer_n']=0
    a['tier']='unavailable'
    tiers=[('type/side/hand/zone/velo/count',['pitch_type','batter_side','pitcher_throws','zone','velo_band','two']),
           ('type/side/hand/zone/count',['pitch_type','batter_side','pitcher_throws','zone','two']),
           ('type/side/hand/zone',['pitch_type','batter_side','pitcher_throws','zone']),
           ('type/side/hand',['pitch_type','batter_side','pitcher_throws'])]
    for name, cols in tiers:
        g=a.groupby(cols,observed=True,dropna=False).fair_depth
        h=a.groupby(cols+['batter_id'],observed=True,dropna=False).fair_depth
        n=g.transform('count')-h.transform('count')
        total=g.transform('sum')-h.transform('sum')
        mask=a.peer.isna() & n.ge(MIN_PEERS)
        a.loc[mask,'peer']=(total/n.replace(0,np.nan))[mask]
        a.loc[mask,'peer_n']=n[mask]
        a.loc[mask,'tier']=name
    a['fair_resid']=(a.depth-a.peer).where(a.fair)
    player=['batter_id','batter_side']
    pg=a.groupby(player,observed=True).fair_resid
    gg=a.groupby(player+['game_pk'],observed=True).fair_resid
    n=pg.transform('count')-gg.transform('count')
    total=pg.transform('sum')-gg.transform('sum')
    a['personal_n']=n
    a['expected']=(a.peer+total/(n+SHRINK)).where(n.ge(MIN_PERSONAL))
    # Exploratory pitch-specific offset, shrunk toward the general offset.
    pk=player+['pitch_type']
    pg2=a.groupby(pk,observed=True).fair_resid
    gg2=a.groupby(pk+['game_pk'],observed=True).fair_resid
    n2=pg2.transform('count')-gg2.transform('count')
    t2=pg2.transform('sum')-gg2.transform('sum')
    general=total/(n+SHRINK)
    pitch_offset=(t2+SHRINK*general)/(n2+SHRINK)
    a['candidate_expected']=(a.peer+pitch_offset).where(a.expected.notna() & n2.ge(20))
    a['residual']=a.depth-a.expected
    # Evaluate like-for-like, held-out focal game; same-season peers remain retrospective.
    v=a[a.fair & a.expected.notna()]
    mae_peer=avg((v.depth-v.peer).abs())
    mae_personal=avg((v.depth-v.expected).abs())
    candidate=v[v.candidate_expected.notna()]
    # Mutually exclusive exclusion reasons, in priority order.
    remaining=d.depth.notna().copy(); exclusions={}
    for name, ok in [('invalid_zone',d.zone.isin(ZONES)),('invalid_batting_side',d.batter_side.isin(['L','R'])),('invalid_pitcher_hand',d.pitcher_throws.isin(['L','R'])),('missing_pitch_type',d.pitch_type.notna()),('invalid_velocity',d.velo_band.notna())]:
        exclusions[name]=int((remaining & ~ok).sum()); remaining &= ok
    validation={'reference_exclusions':exclusions,
                'pitch_specific_candidate':{'n':len(candidate),'general_mae':avg((candidate.depth-candidate.expected).abs()),'candidate_mae':avg((candidate.depth-candidate.candidate_expected).abs()),'selected':False},
                'fair_validation_contacts':len(v),'peer_mae_inches':mae_peer,
                'personal_mae_inches':mae_personal,
                'reference_tiers':{str(k):int(x) for k,x in a.tier.value_counts().items()},
                'eligible_measured_contacts':len(a), 'peer_contacts':int(a.peer.notna().sum()),
                'personalized_contacts':int(a.expected.notna().sum())}
    d=d.join(a[['peer','peer_n','tier','personal_n','expected','residual']])
    return d, validation


def coverage(d):
    rows={}
    for kind,s in d.groupby('kind',observed=True):
        n=int(s.depth.notna().sum())
        rows[str(kind)]={'pitches':len(s),'raw_depth_present':int(s[DEPTH].notna().sum()),
                         'eligible_depth':n,'coverage_pct':rate(n,len(s)),
                         'median_depth':number(s.depth.dropna().median()) if n else None,
                         'p25_depth':number(s.depth.quantile(.25)) if n else None, 'p75_depth':number(s.depth.quantile(.75)) if n else None}
    splits={}
    for (kind, two), group in d[d.kind.isin(['fair','foul'])].groupby(['kind','two'],observed=True):
        splits[f'{kind}/'+('2 strikes' if two else '0–1 strikes')]={'contacts':len(group),'measured':int(group.depth.notna().sum()),'coverage_pct':rate(int(group.depth.notna().sum()),len(group)),'median':number(group.depth.dropna().median()) if group.depth.notna().any() else None}
    by_pitch={}
    for (pitch,kind),group in d[d.kind.isin(['fair','foul'])].groupby(['pitch_type','kind'],observed=True):
        n=int(group.depth.notna().sum())
        by_pitch[f'{pitch}/{kind}']={'contacts':len(group),'measured':n,'coverage_pct':rate(n,len(group)),'median':number(group.depth.dropna().median()) if group.depth.notna().any() else None}
    return {'pitches':len(d),'hitters':int(d.batter_id.nunique()),'games':int(d.game_pk.nunique()),'contact_depth_by_count':splits,'contact_depth_by_pitch':by_pitch,
            'outcomes':rows,'measured_swing_speed':int(d.raw_speed.notna().sum()),
            'measured_swing_length':int(d.raw_length.notna().sum()),
            'competitive_swings':int(d.competitive.sum()),
            'competitive_speed_measured':int(d.speed.notna().sum()),
            'competitive_length_measured':int(d.length.notna().sum()),
            'contact_depth_rejected':int(((d.fair | d.foul) & d[DEPTH].notna() & d.depth.isna()).sum()),
            'unknown_contact_descriptions':{str(k):int(v) for k,v in d.loc[d.kind.eq('other_contact'),'description'].value_counts(dropna=False).items()},
            'contact_whiff_overlap':int((d.contact & d.whiff).sum())}


def contact_row(s, minimum=MIN_DISPLAY):
    n=int(s.depth.notna().sum()); m=int(s.residual.notna().sum()); contacts=int(s.contact.sum()); swings=int(s.swing.sum())
    return {'pitches':len(s),'swings':swings,'contacts':contacts,'tracked':n,'adjusted_n':m,
            'coverage_pct':rate(n,contacts),'adjusted_coverage_pct':rate(m,contacts),
            'depth':number(s.depth.median()) if n>=minimum else None,
            'expected':avg(s.expected,minimum), 'delta':avg(s.residual,minimum),
            'fair_delta':avg(s.loc[s.fair,'residual'],minimum), 'fair_adjusted_n':int(s.loc[s.fair,'residual'].notna().sum()),
            'foul_delta':avg(s.loc[s.foul,'residual'],minimum), 'foul_adjusted_n':int(s.loc[s.foul,'residual'].notna().sum()),
            'whiff_pct':rate(int(s.whiff.sum()),swings) if swings>=minimum else None,
            'xwobacon':number(s.xwoba_con.mean(),3) if s.xwoba_con.notna().sum()>=minimum else None,
            'xwobacon_n':int(s.xwoba_con.notna().sum())}


def distribution(s):
    # Fixed boundaries with explicit tails; shares are within each outcome.
    edges=[-np.inf,0,10,15,20,25,30,35,40,45,50,60,np.inf]
    labels=['<0','0–9','10–14','15–19','20–24','25–29','30–34','35–39','40–44','45–49','50–59','60+']
    result=[]
    for k in ('fair','foul'):
        v=s.loc[s.kind.eq(k),'depth'].dropna()
        hist=np.histogram(v,bins=edges)[0]
        result.append({'outcome':k,'n':len(v),'median':number(v.median()) if len(v)>=MIN_DISPLAY else None,
                       'pct':[rate(int(x),len(v)) for x in hist] if len(v)>=MIN_DISPLAY else [None]*len(labels)})
    return {'labels':labels,'series':result}


def count_row(s):
    swings=int(s.swing.sum()); zs=s[s.in_zone]; os=s[s.out_zone]
    zone_swings=int(zs.swing.sum()); out_pitches=len(os)
    return {'pitches':len(s),'swings':swings,'speed_n':int(s.speed.notna().sum()),'length_n':int(s.length.notna().sum()),
            'speed':avg(s.speed,MIN_DISPLAY),'length':avg(s.length,MIN_DISPLAY),
            'zone_swings':zone_swings,'out_pitches':out_pitches,
            'zone_contact_pct':rate(int(zs.contact.sum()),zone_swings) if zone_swings>=MIN_DISPLAY else None,
            'chase_pct':rate(int(os.swing.sum()),out_pitches) if out_pitches>=MIN_DISPLAY else None,
            'foul_pct':rate(int(s.survival_foul.sum()),swings) if swings>=MIN_DISPLAY else None,
            'whiff_pct':rate(int(s.whiff.sum()),swings) if swings>=MIN_DISPLAY else None,
            'xwobacon':number(s.xwoba_con.mean(),3) if s.xwoba_con.notna().sum()>=MIN_DISPLAY else None,
            'xwobacon_n':int(s.xwoba_con.notna().sum())}


def pa_terminal(d):
    # Only completed, single-batter PAs. Multiple hitter IDs in a PA are excluded.
    key=['game_pk','at_bat_number']
    # An event on an intermediate pitch (e.g. a baserunner event) is not a
    # completed plate appearance. Take the actual final physical pitch first.
    terminal=d.sort_values('pitch_number').drop_duplicates(key,keep='last').copy()
    completed={'single','double','triple','home_run','field_out','force_out',
               'grounded_into_double_play','double_play','triple_play','field_error',
               'fielders_choice','fielders_choice_out','strikeout','strikeout_double_play',
               'walk','intent_walk','hit_by_pitch','sac_fly','sac_fly_double_play',
               'sac_bunt','sac_bunt_double_play','catcher_interf','catcher_interference'}
    terminal=terminal[terminal.events.isin(completed)]
    valid=(d.groupby(key,observed=True).batter_id.nunique().eq(1))
    two=d[d.two].groupby(key,observed=True).size()
    fouled=d[d.two & d.survival_foul].groupby(key,observed=True).size()
    terminal=terminal.set_index(key)
    terminal=terminal[terminal.index.isin(valid[valid].index) & terminal.index.isin(two.index)]
    terminal['k']=terminal.events.isin(['strikeout','strikeout_double_play'])
    terminal['fouled']=terminal.index.isin(fouled.index)
    return terminal.reset_index()


def pa_survival(d):
    terminal=pa_terminal(d)
    result={}
    for batter,s in terminal.groupby('batter_id',observed=True):
        f=s[s.fouled]
        result[int(batter)]={'two_strike_pa':len(s),'strikeouts':int(s.k.sum()),
                             'strikeout_pct':rate(int(s.k.sum()),len(s)) if len(s)>=MIN_DISPLAY else None,
                             'pa_with_foul':len(f),'strikeout_after_foul_pct':rate(int(f.k.sum()),len(f)) if len(f)>=MIN_DISPLAY else None,
                             'pa_without_foul':len(s)-len(f),'strikeout_without_foul_pct':rate(int(s.loc[~s.fouled,'k'].sum()),len(s)-len(f)) if len(s)-len(f)>=MIN_DISPLAY else None}
    return result


def profile(s, survival):
    v=s.depth.dropna(); overall=contact_row(s)
    rows=[]; heat={}
    for pitch,p in s.groupby('pitch_type',observed=True,dropna=True):
        key=str(pitch); row=contact_row(p); row.update(pitch=key,label=NAMES.get(key,key));rows.append(row)
        heat[key]={'all':{},'R':{},'L':{}}
    valid=s[s.zone.isin(ZONES) & s.pitch_type.notna()].copy()
    valid['fair_residual']=valid.residual.where(valid.fair)
    valid['foul_residual']=valid.residual.where(valid.foul)
    # Pool actual pitch rows; never average previously rounded cell values or medians.
    valid['heat_family']=heat_family(valid.pitch_type)
    valid['heat_all']='ALL'
    for key in HEAT_GROUP_LABELS:
        heat[key]={'all':{},'R':{},'L':{}}
    for group_col in ('pitch_type','heat_family','heat_all'):
      for hand,cols in [('all',[group_col,'zone']),('split',[group_col,'pitcher_throws','zone'])]:
        groups=valid.groupby(cols,observed=True,dropna=True).agg(
            pitches=('swing','size'),swings=('swing','sum'),contacts=('contact','sum'),
            tracked=('depth','count'),adjusted_n=('residual','count'),depth=('depth','median'),
            expected=('expected','mean'),delta=('residual','mean'),whiffs=('whiff','sum'),
            fair_delta=('fair_residual','mean'),fair_adjusted_n=('fair_residual','count'),
            foul_delta=('foul_residual','mean'),foul_adjusted_n=('foul_residual','count'))
        for idx,r in groups.iterrows():
            pitch,zone=idx[0],idx[-1]; h='all' if hand=='all' else idx[1]
            if h not in ('all','R','L'):continue
            n=int(r.tracked); m=int(r.adjusted_n); c=int(r.contacts); sw=int(r.swings)
            heat[str(pitch)][h][str(int(zone))]={'pitches':int(r.pitches),'swings':sw,'contacts':c,
                'tracked':n,'adjusted_n':m,'coverage_pct':rate(n,c),'adjusted_coverage_pct':rate(m,c),
                'depth':number(r.depth) if n>=MIN_HEAT else None,'expected':number(r.expected) if m>=MIN_HEAT else None,
                'delta':number(r.delta) if m>=MIN_HEAT else None,
                'fair_delta':number(r.fair_delta) if r.fair_adjusted_n>=MIN_HEAT else None,'fair_adjusted_n':int(r.fair_adjusted_n),
                'foul_delta':number(r.foul_delta) if r.foul_adjusted_n>=MIN_HEAT else None,'foul_adjusted_n':int(r.foul_adjusted_n),
                'whiff_pct':rate(int(r.whiffs),sw) if sw>=MIN_HEAT else None}
    rows.sort(key=lambda r:(-r['pitches'],r['pitch']))
    early=count_row(s[~s.two]); two=count_row(s[s.two]);
    retention=number(100*two['speed']/early['speed'],1) if two['speed'] is not None and early['speed'] else None
    change=number(two['length']-early['length']) if two['length'] is not None and early['length'] is not None else None
    overall.update(two_strike_foul_depth=number(s.loc[s.two & s.foul,'depth'].dropna().median()) if s.loc[s.two & s.foul,'depth'].notna().sum()>=MIN_DISPLAY else None,
                   two_strike_foul_n=int(s.loc[s.two & s.foul,'depth'].notna().sum()),
                   iqr=number(v.quantile(.75)-v.quantile(.25)) if len(v)>=MIN_DISPLAY else None,
                   speed_retention_pct=retention,length_change=change)
    return {'overall':overall,'distribution':distribution(s),'pitch_types':rows,'heatmaps':heat,
            'heatmap_groups':[{'key':key,'label':label} for key,label in HEAT_GROUP_LABELS.items() if key=='ALL' or heat[key]['all']],
            'two_strike':{'early':early,'two':two,'survival':survival or {'two_strike_pa':0,'strikeouts':0,'strikeout_pct':None,'pa_with_foul':0,'strikeout_after_foul_pct':None,'pa_without_foul':0,'strikeout_without_foul_pct':None}}}

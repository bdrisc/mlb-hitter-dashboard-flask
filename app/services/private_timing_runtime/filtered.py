"""Filter a frozen, full-season reference and mechanics population. No refitting on requests."""
import gzip, hashlib, json
import pandas as pd
try:
    from .swing_timing_metrics import contact_row, profile, rate, MIN_DISPLAY, ZONES
except ImportError:
    from swing_timing_metrics import contact_row, profile, rate, MIN_DISPLAY, ZONES

FILTER_FIELDS=('balls','inning_half','game_date','home_team','away_team')
ROW_FIELDS=('game_pk','at_bat_number','pitch_number','batter_id','pitch_type','release_speed','batter_side','pitcher_throws','zone','strikes',*FILTER_FIELDS,'depth','expected','residual','speed','length','xwoba_con','kind','fair','foul','swing','contact','whiff','two','in_zone','out_zone','survival_foul','pa_eligible','pa_k','pa_fouled')
NUMERIC=('depth','expected','residual','speed','length','xwoba_con','release_speed','zone','balls','strikes')
FLAGS=('fair','foul','swing','contact','whiff','two','in_zone','out_zone','survival_foul','pa_eligible','pa_k','pa_fouled')
KEYS=['game_pk','at_bat_number','pitch_number']

def mark_terminal(d,terminal):
    # Do not duplicate the full league dataframe or change pitch order.
    keys=pd.MultiIndex.from_frame(d[KEYS]);t=terminal.set_index(KEYS)
    d['pa_eligible']=keys.isin(t.index)
    d['pa_k']=keys.isin(t.index[t.k])
    d['pa_fouled']=keys.isin(t.index[t.fouled])
    return d

def encode(s):
    v=s[list(ROW_FIELDS)].astype(object);v=v.where(v.notna(),None)
    return gzip.compress(json.dumps(v.to_dict('records'),allow_nan=False,separators=(',',':')).encode(),compresslevel=4,mtime=0)

def decode(raw):
    rows=json.loads(gzip.decompress(raw));d=pd.DataFrame(rows,columns=ROW_FIELDS)
    for k in NUMERIC:d[k]=pd.to_numeric(d[k],errors='coerce')
    for k in FLAGS:d[k]=d[k].astype(bool)
    return d

def native_rows(d):
    # Canonical native selector expects integer count/zone strings, date strings,
    # and None for missing fields, not pandas float/NaN placeholders.
    for r in d[list(('game_pk','at_bat_number','pitch_number','pitch_type','release_speed','pitcher_throws','batter_side','zone','strikes',*FILTER_FIELDS))].to_dict('records'):
        for k in ('zone','strikes','balls'):
            r[k]=int(r[k]) if pd.notna(r[k]) else None
        if pd.isna(r['release_speed']):r['release_speed']=None
        yield r

def survival(s):
    t=s[s.pa_eligible];f=t[t.pa_fouled];nf=t[~t.pa_fouled]
    def k_pct(g):return rate(int(g.pa_k.sum()),len(g)) if len(g)>=MIN_DISPLAY else None
    return {'two_strike_pa':len(t),'strikeouts':int(t.pa_k.sum()),'strikeout_pct':k_pct(t),'pa_with_foul':len(f),'strikeout_after_foul_pct':k_pct(f),'pa_without_foul':len(nf),'strikeout_without_foul_pct':k_pct(nf)}

def filtered_profile(d,filters,selected,bucket_key):
    records=list(native_rows(d));base_idx=[];groups={}
    for i,r in enumerate(records):
        if selected(r,filters):
            base_idx.append(i);groups.setdefault(bucket_key(r,filters['group_by']),[]).append(i)
    group_stats={k:contact_row(d.iloc[idx]) for k,idx in groups.items()}
    idx=groups.get(filters['bucket'],[]) if filters['bucket'] is not None else base_idx
    s=d.iloc[idx]
    # Entire PA history was classified before filtering; only terminal rows
    # select the PA cohort. Count changes are undefined if either side is absent.
    p=profile(s,survival(s));p['groups']=group_stats;p['base_pitches']=len(base_idx);p['selected_pitches']=len(s)
    p['location_cells']={str(z):contact_row(s[s.zone.eq(z)]) for z in ZONES}
    # No duplicate independent chart or table payload required in the UI.
    return p

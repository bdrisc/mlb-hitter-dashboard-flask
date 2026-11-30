"""Local approximation to Savant's competitive-swing definition.
Rank once per hitter-season before splits. The source CSV has no certified
competitive flag in the current schema; ceil and inclusive ties are explicit
local choices. Never requalify swings inside a narrowed dashboard sample.
"""
from math import ceil, isfinite
from app.services.statcast_definitions import SWING, IN_PLAY

FLAG='_competitive_swing_v1'

def valid_number(value, lo, hi):
    if isinstance(value,bool):return None
    try: v=float(value)
    except (TypeError,ValueError,OverflowError): return None
    return v if isfinite(v) and lo < v < hi else None

def _speed(row):
    desc=str(row.get('description') or '').lower()
    if desc not in SWING or desc in ('missed_bunt','foul_bunt','bunt_foul_tip'):return None
    return valid_number(row.get('bat_speed'),0,130)

def annotate_competitive(rows):
    rows=list(rows)
    if all(FLAG in r for r in rows):return rows
    speeds=[_speed(r) for r in rows]
    ranked=sorted((s for s in speeds if s is not None),reverse=True)
    cutoff=ranked[ceil(len(ranked)*.9)-1] if ranked else None
    result=[]
    for row,speed in zip(rows,speeds):
        ev=valid_number(row.get('launch_speed'),0,131)
        bbe=bool(row.get('is_bbe')) or str(row.get('description') or '').lower() in IN_PLAY
        qualifying=speed is not None and (speed>=cutoff or (speed>=60 and bbe and ev is not None and ev>=90))
        result.append({**row,FLAG:qualifying})
    return result

def competitive_swings(rows):
    measured=[];chosen=[]
    for row in annotate_competitive(rows):
        speed=_speed(row)
        if speed is None:continue
        measured.append((row,speed))
        if row[FLAG]:chosen.append((row,speed))
    return measured,chosen

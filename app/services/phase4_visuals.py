"""Phase 4 hitter visualization aggregates; v1, read-only and denominator explicit.

Pass the *same* Phase 3 filtered pitch rows to these functions. Outcome / PA
attribution is inherited from Phase 3 only; these charts never infer a PA from
an earlier pitch in a sequence. Untracked values remain absent, not zero.
"""
from __future__ import annotations
from collections import Counter, defaultdict
from math import isfinite
from statistics import median
from app.services.phase3_analysis import _selected, bucket_key
from app.services.hitter_stats import (
    TRACKED_DESCRIPTIONS, SWINGING_DESCRIPTIONS, WHIFF_DESCRIPTIONS, IN_PLAY,
    IN_ZONE, OUT_ZONE, numeric, compute,
)

from app.services.contact_quality_reconciliation import contact_view
from app.services.league_zone_reference import comparison

VERSION='phase4_visuals_v1'
# Statcast 250x250 coordinate plane: home plate at x 125 / y 199; field
# positions are approximate hit-chart landing coordinates, not trajectories.
COORD_MIN, COORD_MAX = 0.0, 250.0

def valid(value, lo, hi):
    x=numeric(value)
    return x if x is not None and lo<=x<=hi else None

def chosen_rows(rows, filters):
    return [r for r in rows if _selected(r,filters) and (
        filters['bucket'] is None or bucket_key(r,filters['group_by'])==filters['bucket'])]

def _sample(values, limit=2000):
    if len(values)<=limit:return values
    # Stable stratified coverage across game/time ordering.
    return [values[(i*len(values))//limit] for i in range(limit)]

def _pitch_stats(rows):
    eligible=[r for r in rows if str(r.get('pitch_type') or '').upper() not in ('','UN','IN')
              and str(r.get('description') or '').lower() in TRACKED_DESCRIPTIONS]
    swings=sum(str(r.get('description') or '').lower() in SWINGING_DESCRIPTIONS for r in eligible)
    whiffs=sum(str(r.get('description') or '').lower() in WHIFF_DESCRIPTIONS for r in eligible)
    out=[r for r in eligible if r.get('zone') in OUT_ZONE]
    chase=sum(str(r.get('description') or '').lower() in SWINGING_DESCRIPTIONS for r in out)
    return {'pitches':len(rows),'tracked':len(eligible),'swings':swings,'whiffs':whiffs,
            'out_zone':len(out),'chases':chase,
            'swing_pct':round(swings/len(eligible),6) if eligible else None,
            'whiff_pct':round(whiffs/swings,6) if swings else None,
            'chase_pct':round(chase/len(out),6) if out else None}

def create_visuals(rows, season, filters, *, league_reference=None):
    """Return clean JSON-safe chart payload and explicit dropped-measurement counts."""
    sample=chosen_rows(rows,filters)
    bbe=[v for r in sample if (v:=contact_view(r,season)) is not None]
    spray=[];scatter=[];month=defaultdict(list)
    for r in bbe:
        x=valid(r.get('hc_x'),COORD_MIN,COORD_MAX)
        y=valid(r.get('hc_y'),COORD_MIN,COORD_MAX)
        ev=valid(r.get('launch_speed'),1,130)
        la=valid(r.get('launch_angle'),-90,90)
        event=str(r.get('events') or '')
        hand=r.get('batter_side')
        date=r.get('game_date')
        if x is not None and y is not None:
            spray.append({'x':round(x,2),'y':round(y,2),'ev':ev,'la':la,
                          'event':event,'hand':hand})
        if ev is not None and la is not None:
            scatter.append({'ev':round(ev,2),'la':round(la,2),'event':event,
                            'barrel':r.get('launch_speed_angle')==6,'hand':hand})
        if date is not None:
            key=str(date)[:7]
            month[key].append(r)
    trend=[]
    for key,group in sorted(month.items()):
        evs=[v for r in group if not r['_contact_bunt'] and (v:=valid(r.get('launch_speed'),1,130)) is not None]
        hard=sum((valid(r.get('launch_speed'),1,130) or 0)>=95 for r in group)
        classified=[r for r in group if r.get('launch_speed_angle') in (1,2,3,4,5,6)]
        trend.append({'period':key,'bbe':len(group),'ev_n':len(evs),
                      'avg_ev':round(sum(evs)/len(evs),3) if evs else None,
                      'hard_hit_n':hard,
                      'hard_hit_pct':round(hard/len(group),6),
                      'barrel_n':sum(r.get('launch_speed_angle')==6 for r in classified),
                      'barrel_denom':len(group),
                      'barrel_pct':round(sum(r.get('launch_speed_angle')==6 for r in classified)/len(group),6)})

    # Count charts: pre-pitch count, tracked pitch denominator, 12 fixed bins.
    counts=defaultdict(list)
    for row in sample:
        balls=row.get('balls'); strikes=row.get('strikes')
        if balls in range(4) and strikes in range(3):counts[f'{balls}-{strikes}'].append(row)
    by_count=[]
    for b in range(4):
        for s in range(3):
            key=f'{b}-{s}'
            by_count.append({'count':key,**_pitch_stats(counts[key])})

    # Actual plate coordinates in feet; use fixed, conservative display region.
    # Observations outside this region are excluded only from the heatmaps.
    x_min,x_max=-2.0,2.0
    z_min,z_max=1.0,4.8
    nx,nz=12,12
    total=[[0]*nx for _ in range(nz)];swings=[[0]*nx for _ in range(nz)];whiffs=[[0]*nx for _ in range(nz)]
    tracked_with_coords=0
    # Plate width = 17 inches; x/z are catcher-view Statcast coordinates.
    # Stored zone codes classify pitches; recorded boundaries set the display aspect.
    # This is not an ABS ball/strike adjudication.
    zone_cells=[{'zone':i,'pitches':0,'swings':0,'whiffs':0} for i in range(1,10)] + [
        {'zone':i,'pitches':0,'swings':0,'whiffs':0} for i in range(11,15)]
    cell_map={c['zone']:c for c in zone_cells}
    side_counts=defaultdict(Counter)
    zone_heights=[];zone_bottoms=[];zone_tops=[];missing_zone=0; missing_dimensions=0
    for r in sample:
        desc=str(r.get('description') or '').lower()
        if str(r.get('pitch_type') or '').upper() in ('','UN','IN') or desc not in TRACKED_DESCRIPTIONS:continue
        bottom=valid(r.get('sz_bot'),.25,3.5);top=valid(r.get('sz_top'),1.5,6)
        # Use the same stored Statcast zone labels as discipline rates. The
        # geometric rectangle is for display only, never for classification.
        zid=r.get('zone')
        if zid in cell_map:
            cell=cell_map[zid];cell['pitches']+=1
            side=side_counts[(zid,r.get('batter_side'))];side['pitches']+=1
            if desc in SWINGING_DESCRIPTIONS:
                cell['swings']+=1;side['swings']+=1
                if desc in WHIFF_DESCRIPTIONS:
                    cell['whiffs']+=1;side['whiffs']+=1
            if bottom is not None and top is not None and .5<=top-bottom<=4:
                zone_heights.append(top-bottom);zone_bottoms.append(bottom);zone_tops.append(top)
            else:missing_dimensions+=1
        else:missing_zone+=1
        x=valid(r.get('plate_x'),x_min,x_max)
        z=valid(r.get('plate_z'),z_min,z_max)
        if x is None or z is None:continue
        ix=min(nx-1,int((x-x_min)/(x_max-x_min)*nx))
        iz=min(nz-1,int((z-z_min)/(z_max-z_min)*nz))
        total[iz][ix]+=1
        tracked_with_coords+=1
        if desc in SWINGING_DESCRIPTIONS:
            swings[iz][ix]+=1
            if desc in WHIFF_DESCRIPTIONS:whiffs[iz][ix]+=1

    if league_reference is not None:
        for cell in zone_cells:
            cell['league_comparison']=comparison(cell, {side:side_counts[(cell['zone'],side)] for side in ('L','R')}, league_reference)

    hand_splits=[]
    for batting in ('R','L'):
        for throwing in ('R','L'):
            subset=[r for r in sample if r.get('batter_side')==batting and r.get('pitcher_throws')==throwing]
            s=compute(subset,season=season)
            ps=_pitch_stats(subset)
            hand_splits.append({'batter_side':batting,'pitcher_hand':throwing,
                                'pitches':len(subset),'pa_ended':s['counts']['pa'],
                                'avg':s['traditional']['avg']['value'],
                                'slg':s['traditional']['slg']['value'],
                                'swing_pct':ps['swing_pct'],'whiff_pct':ps['whiff_pct'],
                                'chase_pct':ps['chase_pct'],
                                'measured_bbe':s['contact_quality']['avg_ev']['numerator'],
                                'avg_ev':s['contact_quality']['avg_ev']['value']})
    out={
        'version':VERSION,
        'filters':{k:v.isoformat() if hasattr(v,'isoformat') else v for k,v in filters.items()},
        'season':season,
        'sample':{'pitch_rows':len(sample),'bbe':len(bbe),'spray_valid':len(spray),
                  'ev_la_valid':len(scatter),'tracked_location_valid':tracked_with_coords,
                  'dropped_spray':len(bbe)-len(spray),'dropped_ev_la':len(bbe)-len(scatter),
                  'location_outside_display_or_missing':_pitch_stats(sample)['tracked']-tracked_with_coords},
        'spray':{'points':_sample(spray),'measured':len(spray),'plotted':min(len(spray),2000),
                 'coords':'Statcast hc_x/hc_y (250x250 field map); not flight trajectories'},
        'ev_la':{'points':_sample(scatter),'measured':len(scatter),'plotted':min(len(scatter),2000)},
        'by_count':by_count,
        'location':{'x_range':[x_min,x_max],'z_range':[z_min,z_max],'columns':nx,'rows':nz,
                    'tracked_in_display':tracked_with_coords,'pitches':total,'swings':swings,'whiffs':whiffs,
                    'zone_grid':{'cells':zone_cells,'plate_width_ft':17/12,
                                 'median_height_ft':median(zone_heights) if zone_heights else None,
                                 'median_bottom_ft':median(zone_bottoms) if zone_bottoms else None,
                                 'median_top_ft':median(zone_tops) if zone_tops else None,
                                 'located_with_zone':sum(c['pitches'] for c in zone_cells),'located_missing_zone':missing_zone,
                                 'classification':'statcast_zone_code','dimension_sample':len(zone_heights),
                                 'missing_dimensions':missing_dimensions,
                                 'display_height_ft':median(zone_heights) if zone_heights else 2.0,
                                 'display_height_fallback':not bool(zone_heights),
                                 'perspective':'catcher','plane':'middle' if season==2026 else 'front'}},
        'trends':trend,
        'handedness':hand_splits,
        'scope_note':'Charts follow Phase 3 pitch-row filters. Terminal PA results are not attributed to earlier pitches. '
                     'Counts are pre-pitch. Invalid/missing measurements are excluded and reported.',
    }
    return out

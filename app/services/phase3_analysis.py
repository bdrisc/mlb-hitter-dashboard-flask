"""Phase 3 filtered hitter performance, pitch family/type/velocity comparisons.

The unit of selection is a *pitch row*. Pitch rates count selected tracked
pitches; batting statistics count *official terminal PA rows* whose last pitch
matches the filter. They are never the batter's stats over every PA in which
that pitch happened earlier. Groups partition the same base pitch sample.
Published FanGraphs snapshots are never apportioned across these groups.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from math import isfinite
import re

from app.services.hitter_stats import compute, platoon
from app.services.competitive_swings import annotate_competitive
from app.services.pitch_families import PITCH_FAMILY_ORDER, pitch_family

GROUP_MODES = ('families', 'types', 'velocity')
# Counts before the pitch, from the hitter's perspective. Two strikes overlaps.
COUNT_GROUPS = {
    'ahead': '1-0,2-0,2-1,3-0,3-1',
    'behind': '0-1,0-2,1-2',
    'even': '0-0,1-1,2-2',
    'two_strikes': '0-2,1-2,2-2,3-2',
}

VELOCITY_BANDS = (
    ('lt80', 'Under 80 mph'), ('80_84', '80–84.9 mph'),
    ('85_89', '85–89.9 mph'), ('90_94', '90–94.9 mph'),
    ('95_99', '95–99.9 mph'), ('ge100', '100+ mph'),
    ('missing', 'Unmeasured'),
)
PITCH_NAMES = {
    'FF':'4-Seam Fastball','FA':'Fastball','FT':'2-Seam Fastball','SI':'Sinker','FC':'Cutter',
    'SL':'Slider','ST':'Sweeper','CU':'Curveball','KC':'Knuckle Curve','CS':'Slow Curve',
    'SV':'Slurve','CH':'Changeup','FS':'Splitter','FO':'Forkball','SC':'Screwball',
    'KN':'Knuckleball','EP':'Eephus','PO':'Pitchout','UN':'Unclassified','IN':'Unclassified',
}


def _speed(row):
    value = row.get('release_speed')
    try:
        v=float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return v if isfinite(v) and 0 < v < 130 else None


def velocity_band(row):
    mph=_speed(row)
    if mph is None: return 'missing'
    if mph < 80: return 'lt80'
    if mph < 85: return '80_84'
    if mph < 90: return '85_89'
    if mph < 95: return '90_94'
    if mph < 100: return '95_99'
    return 'ge100'


def bucket_key(row, mode):
    if mode == 'families':
        # Canonical map from pitch type, not an unversioned guessed UI category.
        return pitch_family(row.get('pitch_type'))
    if mode == 'types':
        return str(row.get('pitch_type') or 'UN').upper()
    if mode == 'velocity':
        return velocity_band(row)
    raise ValueError('group_by must be families, types, or velocity')


def _filter_set(value, allowed, name):
    if value is None or not str(value).strip():return None
    if not isinstance(value,str) or len(value)>150:raise ValueError(f'Invalid {name} selection')
    values=[v.strip() for v in value.split(',')]
    if any(v not in allowed for v in values):raise ValueError(f'Invalid {name} selection')
    return ','.join(v for v in allowed if v in values)


def validate_filters(*, season, pitcher_hand=None, batter_side=None, count=None,
                     date_from=None, date_to=None, group_by='families', bucket=None, zones=None,
                     team=None, opponent=None, home_away=None, count_group=None):
    """Canonical coercion and validation, shared by Flask and pure unit tests."""
    if season not in (2025, 2026):
        raise ValueError('Only audited 2025 and 2026 seasons are available')
    pitcher_hand=(pitcher_hand or '').strip().upper() or None
    batter_side=(batter_side or '').strip().upper() or None
    if pitcher_hand not in (None, 'L', 'R'):
        raise ValueError('pitcher_hand must be R or L')
    if batter_side not in (None, 'L', 'R'):
        raise ValueError('batter_side must be R or L')
    for value,label in ((team,'team'),(opponent,'opponent')):
        if value and not re.fullmatch(r'[A-Za-z0-9]{2,5}',value.strip()):
            raise ValueError(f'{label} must be an MLB team abbreviation')
    team=(team or '').strip().upper() or None
    opponent=(opponent or '').strip().upper() or None
    home_away=(home_away or '').strip().lower() or None
    if home_away not in (None,'home','away'):
        raise ValueError('home_away must be home or away')
    if count_group:
        if count_group not in COUNT_GROUPS:
            raise ValueError('count_group must be ahead, behind, even or two_strikes')
        if count:
            raise ValueError('count_group cannot be combined with individual counts')
        count=COUNT_GROUPS[count_group]
    count=_filter_set(count, tuple(f'{b}-{s}' for b in range(4) for s in range(3)), 'count')
    zones=_filter_set(zones, tuple(str(i) for i in (*range(1,10),11,12,13,14)), 'zones')
    group_by=(group_by or 'families').strip().lower()
    if group_by not in GROUP_MODES:
        raise ValueError('group_by must be families, types, or velocity')
    bucket=(bucket or '').strip() or None
    if bucket and len(bucket) > 40:
        raise ValueError('bucket is too long')
    dates={}
    for key, value in (('date_from',date_from),('date_to',date_to)):
        if value:
            try: d=date.fromisoformat(value) if isinstance(value,str) else value
            except (TypeError, ValueError) as exc:raise ValueError(f'{key} must be YYYY-MM-DD') from exc
            if not isinstance(d,date) or d.year != season:
                raise ValueError(f'{key} must be in selected season')
            dates[key]=d
        else:dates[key]=None
    if dates['date_from'] and dates['date_to'] and dates['date_from']>dates['date_to']:
        raise ValueError('date_from must not be after date_to')
    return {'pitcher_hand':pitcher_hand,'batter_side':batter_side,'count':count,'zones':zones,
            'date_from':dates['date_from'],'date_to':dates['date_to'],
            'group_by':group_by,'bucket':bucket,'team':team,'opponent':opponent,
            'home_away':home_away}


def _teams(row):
    half=str(row.get('inning_half') or '').lower()
    if half.startswith('top'):
        return 'away',str(row.get('away_team') or '').upper(),str(row.get('home_team') or '').upper()
    if half.startswith('bot'):
        return 'home',str(row.get('home_team') or '').upper(),str(row.get('away_team') or '').upper()
    return None,None,None


def _selected(row, filters):
    if filters['team'] or filters['opponent'] or filters['home_away']:
        home_away,team,opponent=_teams(row)
        if filters['team'] and team != filters['team']:return False
        if filters['opponent'] and opponent != filters['opponent']:return False
        if filters['home_away'] and home_away != filters['home_away']:return False
    if filters['pitcher_hand'] and row.get('pitcher_throws') != filters['pitcher_hand']:
        return False
    if filters['batter_side'] and row.get('batter_side') != filters['batter_side']:
        return False
    if filters['count'] and f"{row.get('balls')}-{row.get('strikes')}" not in filters['count'].split(','):
        return False
    if filters.get('zones') and str(row.get('zone')) not in filters['zones'].split(','):
        return False
    d=row.get('game_date')
    if d:
        if isinstance(d,str):d=date.fromisoformat(d)
        if filters['date_from'] and d < filters['date_from']:return False
        if filters['date_to'] and d > filters['date_to']:return False
    elif filters['date_from'] or filters['date_to']:
        return False
    return True


def bucket_available(rows, base, filters):
    bucket=filters['bucket']
    if bucket is None:return True
    if any(bucket_key(r,filters['group_by'])==bucket for r in base):return True
    # A count/zone intersection may be empty; retain a real season pitch group.
    return bool((filters.get('count') or filters.get('zones')) and
                any(bucket_key(r,filters['group_by'])==bucket for r in rows))


def _summary(result):
    keys=('counts','traditional','discipline','contact_quality','expected','power','batted_ball','bat_tracking','denominators','review_flags')
    return {key:result[key] for key in keys}


def build_analysis(rows, *, season, filters):
    """Pure, deterministic analysis. `rows` must be a single hitter-season.

    Table groups are calculated *before* the selected-bucket drilldown. This
    prevents the comparison view disappearing after clicking a group.
    """
    rows=annotate_competitive(rows)
    mode=filters['group_by']
    season_teams=set(); opponents=set()
    for row in rows:
        _, team, opponent = _teams(row)
        if team:season_teams.add(team)
        if opponent:opponents.add(opponent)
    base=[row for row in rows if _selected(row,filters)]
    grouped=defaultdict(list)
    for row in base:grouped[bucket_key(row,mode)].append(row)
    if not bucket_available(rows,base,filters):
        raise ValueError(f'Unknown or unavailable {mode} group: {filters["bucket"]}')
    sample=grouped.get(filters['bucket'],[]) if filters['bucket'] is not None else base
    summary=compute(sample,season=season)
    splits=platoon(sample,season=season)
    mix_total=len(base)
    grouped_results=[]
    if mode == 'families':keys=[x for x in PITCH_FAMILY_ORDER if x in grouped]
    elif mode == 'velocity':keys=[code for code,_ in VELOCITY_BANDS if code in grouped]
    else:keys=sorted(grouped,key=lambda x:(-len(grouped[x]),x))
    for key in keys:
        group_rows=grouped[key]
        stats=compute(group_rows,season=season)
        if mode == 'families':label=key
        elif mode == 'velocity':label=dict(VELOCITY_BANDS)[key]
        else:
            titles=Counter(str(x.get('pitch_name') or '').strip() for x in group_rows if x.get('pitch_name'))
            if titles:
                most=titles.most_common(1)[0][0]
                label=f'{most} ({key})'
            else:label=f'{PITCH_NAMES.get(key,"Pitch Type")} ({key})'
        velos=[v for r in group_rows if (v:=_speed(r)) is not None]
        grouped_results.append({
            'avg_velocity':round(sum(velos)/len(velos),3) if velos else None,
            'measured_velocity_pitches':len(velos),
            'key':key,'label':label,'pitches':len(group_rows),
            'share_pct':round(100*len(group_rows)/mix_total,3) if mix_total else None,
            'tracked_pitches':stats['counts']['tracked_eligible_pitches'],
            'pa_ended':stats['counts']['pa'],'bbe':stats['counts']['bbe'],
            'traditional':{k:stats['traditional'][k] for k in ('avg','obp','slg','iso','k_pct','bb_pct')},
            'discipline':{k:stats['discipline'][k] for k in ('swing_pct','chase_pct','whiff_pct','contact_pct')},
            'contact_quality':{k:stats['contact_quality'][k] for k in ('avg_ev','hard_hit_pct','barrel_pct')},
            'expected':{k:stats['expected'][k] for k in ('xba','xslg','xwoba')},
        })
    return {
        'season':season,'filters':{k:(v.isoformat() if isinstance(v,date) else v) for k,v in filters.items()},
        'is_full_season':all(filters.get(k) is None for k in (
            'pitcher_hand','batter_side','count','zones','date_from','date_to','bucket',
            'team','opponent','home_away')),
        'selected_bucket':filters['bucket'], 'group_by':mode,
        'base_pitches':len(base),'selected_pitches':len(sample),
        'available_teams':sorted(season_teams), 'available_opponents':sorted(opponents),
        'stats':_summary(summary),
        'platoon_splits':{hand:{'counts':sp['counts'],'traditional':sp['traditional'],
            'discipline':sp['discipline'],'contact_quality':sp['contact_quality'],'expected':sp['expected']}
            for hand,sp in splits.items()},
        'groups':grouped_results,
        'group_totals':{'pitches':sum(g['pitches'] for g in grouped_results),
                        'tracked_pitches':sum(g['tracked_pitches'] for g in grouped_results),
                        'pa_ended':sum(g['pa_ended'] for g in grouped_results)},
        'definitions_version':'phase3_pitch_groups_v1',
        'attribution_note':(
          'Pitches, swings and whiffs count selected pitch rows. PA/AB/H/HR and slash stats count '
          'only plate appearances that END on a selected pitch. These are not all plate appearances '
          'where a selected pitch appeared earlier in the sequence. A count filter uses the '
          'count BEFORE each pitch, including the terminal pitch.'),
        'denominator_note':(
          'Pitch mix share = group pitch rows / all rows after non-group filters; chase = '
          'out-of-zone swings / classified out-of-zone pitches; whiff = misses / swings; '
          'hard-hit = EV>=95 / all statistical BBE; barrel = barrels / all statistical BBE.'),
    }

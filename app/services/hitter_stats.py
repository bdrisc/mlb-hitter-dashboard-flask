"""Phase 2 hitter statistics: transparent event-ledger and measured-pitch rules.

Pure Python on purpose: tested independently of Flask/SQLAlchemy, portable to an
external data audit. A season and batter are always selected by the calling query.
Percentages are numeric fractions in JSON (UI converts to %). No silently filled
missing measurements in tracking metrics. Expected metrics exclude unmeasured contact; legacy fallback is audit-only.
Historical FG wOBA *weights* are not FG published outputs.
"""
from __future__ import annotations

from collections import Counter
from math import isfinite
from statistics import mean

from app.services.competitive_swings import annotate_competitive, competitive_swings, valid_number
from app.services.statcast_definitions import SWING, WHIFF, CONTACT, IN_PLAY
from app.services.contact_quality_reconciliation import contact_view

# FanGraphs Guts! historical annual linear weights, not precomputed player stats.
# Source: https://www.fangraphs.com/tools/guts?type=cn
# 2025 and final 2026 constants verified against user-provided Guts screenshot, 2026-11-28.
FG_WOBA_WEIGHTS = {
    2025: {'ubb': .691, 'hbp': .722, 'single': .882, 'double': 1.252, 'triple': 1.584, 'home_run': 2.037},
    2026: {'ubb': .698, 'hbp': .729, 'single': .890, 'double': 1.261, 'triple': 1.596, 'home_run': 2.049},
}
HITS = {'single','double','triple','home_run'}
STRIKEOUTS = {'strikeout','strikeout_double_play'}
WALKS = {'walk', 'intent_walk'}
SAC_FLIES = {'sac_fly','sac_fly_double_play'}
SAC_BUNTS = {'sac_bunt','sac_bunt_double_play'}
HBP = {'hit_by_pitch'}
CI = {'catcher_interf'}
# Statcast data may mark incomplete/truncated plate appearances in the events field;
# these are NOT credited as an official PA. Unsupported events are flagged for review.
OFFICIAL_PA_EVENTS = HITS | STRIKEOUTS | WALKS | SAC_FLIES | SAC_BUNTS | HBP | CI | {
    'field_out','force_out','grounded_into_double_play','field_error','fielders_choice',
    'double_play','fielders_choice_out','triple_play',
}
EXCLUDED_PA_EVENTS = {'truncated_pa', 'caught_stealing_2b', 'caught_stealing_3b',
    'caught_stealing_home', 'pickoff_1b', 'pickoff_2b', 'pickoff_3b',
    'pickoff_caught_stealing_2b', 'pickoff_caught_stealing_3b',
    'pickoff_caught_stealing_home', 'balk','wild_pitch','passed_ball','stolen_base_2b',
    'stolen_base_3b','stolen_base_home','other_advance','game_advisory'}
IN_ZONE = frozenset(range(1,10))
OUT_ZONE = frozenset(range(11,15))
SWINGING_DESCRIPTIONS = SWING | {'swinging_pitchout'}
WHIFF_DESCRIPTIONS = WHIFF | {'swinging_pitchout'}
# 'bunt_foul_tip' is treated as contact consistent with Phase 1 flags.
CONTACT_DESCRIPTIONS = CONTACT
TRACKED_DESCRIPTIONS = SWINGING_DESCRIPTIONS | {
    'ball','blocked_ball','called_strike','hit_by_pitch','pitchout',
}
BB_TYPES = ('ground_ball','line_drive','fly_ball','popup')


def numeric(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        v=float(value)
        return v if isfinite(v) else None
    except (ValueError, TypeError, OverflowError):
        return None


def ratio(num, denom):
    return (num/denom) if denom else None


def rate(num, denom, *, note=None, coverage=None):
    return {'value': round(num / denom, 6) if denom else None,
            'numerator': num, 'denominator': denom,
            'status': 'ok' if denom else 'not_available',
            **({'note':note} if note else {}),
            **({'coverage': coverage} if coverage is not None else {})}


def avg(values):
    return round(mean(values),3) if values else None


def number(value, *, n=None, d=None, note=None, status=None):
    return {'value': round(value, 6) if value is not None else None,
            'numerator': n, 'denominator': d,
            'status': status or ('ok' if value is not None else 'not_available'),
            **({'note': note} if note else {})}


def pct_rank(values, q):
    """Explicit nearest-rank/linear interpolation percentile, numpy-free."""
    if not values:return None
    s=sorted(values)
    pos=(len(s)-1)*q
    a=int(pos); b=min(a+1,len(s)-1)
    return round(s[a]+(s[b]-s[a])*(pos-a),3)


def compute(rows, *, season, pitcher_hand=None, _legacy_expected=False, _legacy_contact=False):
    """Compute filtered outcomes, pitch discipline and tracked measurements.

    Rows must be limited to ONE batter and ONE regular season at the caller.
    `pitcher_hand` split attribution: PA results credited to the last pitch's
    pitcher; discipline uses the actual pitcher of every pitch.
    """
    if season not in (2025, 2026):
        raise ValueError('Only audited 2025/2026 season definitions are supported')
    if pitcher_hand not in (None,'R','L'):
        raise ValueError('pitcher_hand must be R or L')
    rows=annotate_competitive(rows)
    if pitcher_hand:rows=[r for r in rows if r.get('pitcher_throws') == pitcher_hand]
    counts=Counter()
    event_counts=Counter()
    bbtypes=Counter()
    missing=Counter()
    evs=[]; angles=[]; bbs=[]; measured_ev=measured_la=0
    xba_sum=xslg_sum=xwoba_sum=0.0
    quality_classified=0
    source_denom=0.0
    expected_fallback=Counter()
    expected_omitted=Counter()
    expected_source=Counter()
    weights=FG_WOBA_WEIGHTS[season]
    for r in rows:
        desc=(r.get('description') or '').lower()
        event=(r.get('events') or '').lower()
        pitch_code=(r.get('pitch_type') or '').upper()
        eligible=pitch_code not in ('','UN','IN') and desc in TRACKED_DESCRIPTIONS
        swing=desc in SWINGING_DESCRIPTIONS
        whiff=desc in WHIFF_DESCRIPTIONS
        contact=desc in CONTACT_DESCRIPTIONS
        bbe=contact_view(r,season,legacy=_legacy_contact)
        counts['rows']+=1
        if event:
            if event in OFFICIAL_PA_EVENTS:
                counts['pa']+=1
                event_counts[event]+=1
                if event not in WALKS|HBP|SAC_FLIES|SAC_BUNTS|CI and not r.get('_official_no_ab'):counts['ab']+=1
            elif event not in EXCLUDED_PA_EVENTS:
                missing['unknown_terminal_events']+=1
        if eligible:
            counts['eligible_pitches']+=1
            if swing:counts['swings']+=1
            if whiff:counts['whiffs']+=1
            if contact:counts['contacts']+=1
            zone=r.get('zone')
            if zone in IN_ZONE:
                counts['in_zone']+=1
                if swing:counts['in_zone_swings']+=1
                if contact:counts['in_zone_contacts']+=1
            elif zone in OUT_ZONE:
                counts['out_zone']+=1
                if swing:counts['out_zone_swings']+=1
                if contact:counts['out_zone_contacts']+=1
            else:missing['unclassified_zone']+=1
        if bbe is not None:
            counts['bbe']+=1
            if bbe['_contact_bunt']:counts['bunt_bbe']+=1
            if bbe['_contact_source']=='local_approximation':missing['contact_source_unverified']+=1
            typ=(bbe.get('bb_type') or '').lower()
            if typ in BB_TYPES:bbtypes[typ]+=1
            else:missing['bbe_without_bb_type']+=1
            ev=numeric(bbe.get('launch_speed'))
            if ev is not None and 0<ev<=130:
                measured_ev+=1
                if not bbe['_contact_bunt']:evs.append(ev)
                if ev>=95:counts['hard_hit']+=1
            else:missing['bbe_without_valid_ev']+=1
            la=numeric(bbe.get('launch_angle'))
            if la is not None and -90<=la<=90:
                measured_la+=1
                if not bbe['_contact_bunt']:angles.append(la)
            else:missing['bbe_without_valid_la']+=1
            if bbe['_contact_sweet'] is True or (bbe['_contact_sweet'] is None and la is not None and 8<=la<=32):counts['sweet_spot']+=1
            quality=bbe.get('launch_speed_angle')
            if quality in (1,2,3,4,5,6):
                quality_classified+=1
                if quality==6:counts['barrels']+=1
            else:missing['bbe_without_classification']+=1
        if swing and valid_number(r.get('bat_speed'),0,130) is None:
            missing['swings_without_valid_bat_speed']+=1
        # Expected contact inputs are metric-specific. Non-contact AB (K) is zero.
        # Missing contact estimates are excluded from numerator AND denominator.
        # The historical observed-outcome policy is retained only for audit replay.
        is_ab=event in OFFICIAL_PA_EVENTS and event not in WALKS|HBP|SAC_FLIES|SAC_BUNTS|CI and not r.get('_official_no_ab')
        if is_ab and event not in STRIKEOUTS:
            xb=numeric(r.get('estimated_ba_using_speedangle'))
            xs=numeric(r.get('estimated_slg_using_speedangle'))
            if xb is None or xs is None:missing['ab_bbe_without_expected']+=1
            if xb is None or not 0<=xb<=1:
                if _legacy_expected:
                    xb=float(event in HITS);expected_fallback['xba']+=1
                else:
                    xb=0.;expected_omitted['xba']+=1
            else:expected_source['xba']+=1
            if xs is None or not 0<=xs<=4:
                if _legacy_expected:
                    xs={'single':1.,'double':2.,'triple':3.,'home_run':4.}.get(event,0.)
                    expected_fallback['xslg']+=1
                else:
                    xs=0.;expected_omitted['xslg']+=1
            else:expected_source['xslg']+=1
            xba_sum+=xb;xslg_sum+=xs
        if event in OFFICIAL_PA_EVENTS and event not in SAC_BUNTS|CI|{'intent_walk'} and not r.get('_official_no_ab'):
            wd=numeric(r.get('woba_denom'))
            xv=numeric(r.get('estimated_woba_using_speedangle'))
            if wd is None or wd<=0 or xv is None:
                missing['woba_eligible_missing_source_expected']+=1
            else:source_denom+=wd
            actual=numeric(r.get('woba_value'))
            weight_key='ubb' if event=='walk' else 'hbp' if event in HBP else event
            event_weight=weights.get(weight_key,0.)
            if event in STRIKEOUTS:
                contribution=0.
            elif event=='walk' or event in HBP:
                # Real BB/HBP are not contact predictions. Use Savant event weights
                # when present; legacy caches may carry the weight in the expected field.
                if actual is not None and 0<actual<=3:contribution=actual
                elif xv is not None and 0<xv<=3:contribution=xv
                else:
                    contribution=event_weight;expected_fallback['xwoba_noncontact_weight']+=1
            elif xv is not None and 0<=xv<=3:
                contribution=xv;expected_source['xwoba']+=1
            elif _legacy_expected:
                contribution=actual if actual is not None and 0<=actual<=3 and (event not in HITS or actual>0) else event_weight
                expected_fallback['xwoba']+=1
            else:
                contribution=0.;expected_omitted['xwoba']+=1
            xwoba_sum+=contribution
    hits=sum(event_counts[k] for k in HITS)
    singles=event_counts['single']; doubles=event_counts['double']; triples=event_counts['triple'];hr=event_counts['home_run']
    bb=sum(event_counts[k] for k in WALKS);ibb=event_counts['intent_walk'];ubb=bb-ibb
    hbp=event_counts['hit_by_pitch'];sf=sum(event_counts[k] for k in SAC_FLIES)
    sh=sum(event_counts[k] for k in SAC_BUNTS);ci=event_counts['catcher_interf']
    k=sum(event_counts[k] for k in STRIKEOUTS)
    ab=counts['ab'];pa=counts['pa'];tb=singles+2*doubles+3*triples+4*hr
    obp_denom=ab+bb+hbp+sf
    batted_n=sum(bbtypes.values())
    weights=FG_WOBA_WEIGHTS[season]
    woba_denom=ab+ubb+hbp+sf
    woba_numer=(weights['ubb']*ubb+weights['hbp']*hbp+weights['single']*singles+
                weights['double']*doubles+weights['triple']*triples+weights['home_run']*hr)
    ba=ratio(hits,ab); obp=ratio(hits+bb+hbp,obp_denom); slg=ratio(tb,ab)
    def expected_metric(key, total, denominator):
        fallback=expected_fallback[key]
        omitted=expected_omitted[key]
        eligible_denominator=denominator
        denominator-=omitted
        weight_fallback=expected_fallback['xwoba_noncontact_weight'] if key=='xwoba' else 0
        note='Calculated from selected terminal events and Statcast expected contact values.'
        if omitted:note+=f' Excluded {omitted} terminal contact event(s) without a valid expected estimate from numerator and denominator.'
        if fallback:note+=f' Observed outcome substituted for {fallback} missing contact estimate(s).'
        if weight_fallback:note+=f' Annual FanGraphs weights used for {weight_fallback} BB/HBP without a source weight.'
        if missing['unknown_terminal_events']:note+=' Unrecognized terminal events excluded.'
        if not denominator:note='No eligible measured expected-stat outcomes.'
        return {**number(ratio(total,denominator),n=round(total,6),d=denominator,note=note),
                'source':'calculated_statcast','contact_estimates':expected_source[key],
                'contact_actual_fallback':fallback,'contact_missing_omitted':omitted,
                'eligible_denominator_before_omissions':eligible_denominator,
                'noncontact_weight_fallback':weight_fallback}
    measured_swings, competitive=competitive_swings(rows)
    speeds=[speed for _,speed in competitive]
    competitive_lengths=[v for row,_ in competitive if (v:=valid_number(row.get("swing_length"),0,15)) is not None]
    return {
      'season':season,'pitcher_hand':pitcher_hand, 'scope':'full_season' if pitcher_hand is None else 'platoon_split',
      'counts':{'pitches':counts['rows'],'tracked_eligible_pitches':counts['eligible_pitches'],
        'pa':pa,'ab':ab,'h':hits,'single':singles,'double':doubles,'triple':triples,'hr':hr,
        'bb':bb,'ibb':ibb,'hbp':hbp,'sf':sf,'sh':sh,'ci':ci,'so':k,'tb':tb,'bbe':counts['bbe'],
        'xbh':doubles+triples+hr},
      'traditional':{
        'avg':rate(hits,ab),'obp':rate(hits+bb+hbp,obp_denom),'slg':rate(tb,ab),
        'ops':number(obp+slg if obp is not None and slg is not None else None),
        'iso':number(slg-ba if slg is not None and ba is not None else None),
        'babip':rate(hits-hr, ab-k-hr+sf),
        'k_pct':rate(k,pa), 'bb_pct':rate(bb,pa),
        'woba_fg_weights':rate(woba_numer,woba_denom,note='Computed with published annual FG weights; not a published FanGraphs player value'),
      },
      'discipline':{
        'swing_pct':rate(counts['swings'],counts['eligible_pitches']),
        'whiff_pct':rate(counts['whiffs'],counts['swings']),
        'swstr_pct':rate(counts['whiffs'],counts['eligible_pitches']),
        'contact_pct':rate(counts['contacts'],counts['swings']),
        'zone_pct':rate(counts['in_zone'],counts['in_zone']+counts['out_zone']),
        'chase_pct':rate(counts['out_zone_swings'],counts['out_zone']),
        'z_swing_pct':rate(counts['in_zone_swings'],counts['in_zone']),
        'o_contact_pct':rate(counts['out_zone_contacts'],counts['out_zone_swings']),
        'z_contact_pct':rate(counts['in_zone_contacts'],counts['in_zone_swings']),
      },
      'contact_quality':{
        'avg_ev':number(avg(evs),n=len(evs),d=counts['bbe'],note='MPH; measured non-bunt statistical BBE'),
        'ev90':number(pct_rank(evs,.90),n=len(evs),d=counts['bbe'],note='90th percentile of measured non-bunt statistical BBE'),
        'avg_la':number(avg(angles),n=len(angles),d=counts['bbe'],note='Degrees; measured non-bunt statistical BBE'),
        'hard_hit_pct':rate(counts['hard_hit'],(measured_ev if _legacy_contact else counts['bbe']),note='EV at least 95 MPH / all statistical BBE' if not _legacy_contact else 'Historical replay: measured EV denominator'),
        'barrel_pct':rate(counts['barrels'],(quality_classified if _legacy_contact else counts['bbe']),note='Statcast barrels / all statistical BBE' if not _legacy_contact else 'Historical replay: classified BBE denominator'),
        'sweet_spot_pct':rate(counts['sweet_spot'],(measured_la if _legacy_contact else counts['bbe']),note='Savant sweet-spot event flags / all statistical BBE; unaudited rows use rounded-angle approximation'),
      },
      'power':{'hr_per_pa':rate(hr,pa),'xbh_per_hit':rate(doubles+triples+hr,hits),
               'hr_per_fb':rate(hr,bbtypes['fly_ball'],note='Descriptive HR / classified fly balls; denominator classification varies; NOT a published FG HR/FB%')},
      'batted_ball':{f'{t}_pct':rate(bbtypes[t],batted_n,note='Based on source bb_type; classified BBE only') for t in BB_TYPES},
      'expected':{
        'xba':expected_metric('xba',xba_sum,ab),
        'xslg':expected_metric('xslg',xslg_sum,ab),
        'xwoba':expected_metric('xwoba',xwoba_sum,woba_denom),
      },
      'bat_tracking':{
        'avg_bat_speed':number(avg(speeds),n=len(speeds),d=len(speeds),
          note='Local competitive swings: fastest 90% plus 60+ mph swings with 90+ mph EV; hitter-season eligibility fixed before filters, mph'),
        'fast_swing_pct':rate(sum(v>=75 for v in speeds),len(speeds),note='At least 75 mph among competitive swings'),
        'avg_swing_length':number(avg(competitive_lengths),n=len(competitive_lengths),d=len(speeds),note='Feet, competitive swings with valid swing length'),
      },
      'denominators':{'pitch_rate':counts['eligible_pitches'], 'swings':counts['swings'],
        'in_zone_pitches':counts['in_zone'],'out_zone_pitches':counts['out_zone'],
        'bbe':counts['bbe'],'bbe_ev':measured_ev,'bbe_la':measured_la,'nonbunt_ev':len(evs),'nonbunt_la':len(angles),'bunt_bbe':counts['bunt_bbe'],
        'bbe_classified_quality':quality_classified,'bbe_type_classified':batted_n,
        'measured_bat_swings':len(measured_swings),'competitive_swings':len(speeds),
        'woba_denominator':woba_denom,
        'full_expected_woba_source_denominator':source_denom},
      'review_flags':dict(sorted(missing.items())),
      'event_counts':dict(sorted(event_counts.items())),
      'definitions_version':'phase2_statcast_v2_expected' if _legacy_expected else 'phase2_statcast_v3_measured_expected',
      'notes':[
        'Only official terminal PA events count as PA; truncated PAs are not charged.',
        'Pitch denominators exclude unclassified and automatic events. Zone rates use Statcast zones 1–9 and 11–14, excluding unknown zone.',
        'Contact quality uses historical Savant event flags and refreshed contact measurements; EV/LA averages exclude bunts. Hard-hit, barrel and sweet-spot rates use all statistical BBE.',
        'Statcast plate_x and strike-zone definitions differ between 2025 and 2026; no cross-year location combination.',
        'Filtered platoon PA outcomes are attributed to the pitcher of the terminal pitch. Season-only published FG values are never split.',
      ]
    }


def platoon(rows, *, season):
    rows=annotate_competitive(rows)
    return {hand:compute(rows,season=season,pitcher_hand=hand) for hand in ('R','L')}


def compute_legacy_expected(rows, *, season, pitcher_hand=None):
    """Historical observed-outcome policy for reproducing archived diagnostics only."""
    return compute(rows, season=season, pitcher_hand=pitcher_hand, _legacy_expected=True)

"""Presentation reference only: league rates matched to season, zone and batting side.

Counts use the existing tracked-pitch/swing/whiff definitions. References are
pitch-weighted (swing rate) or swing-weighted (whiff rate), never hitter means.
"""
from __future__ import annotations
from sqlalchemy import case, func, select
from app.services.hitter_stats import TRACKED_DESCRIPTIONS, SWINGING_DESCRIPTIONS, WHIFF_DESCRIPTIONS

ZONES = tuple(range(1, 10)) + tuple(range(11, 15))


def reference_query(pitch, game, season):
    p, g = pitch.c, game.c
    desc = func.lower(p.description)
    return (select(p.batter_side, p.zone, func.count().label('pitches'),
                   func.sum(case((desc.in_(sorted(SWINGING_DESCRIPTIONS)), 1), else_=0)).label('swings'),
                   func.sum(case((desc.in_(sorted(WHIFF_DESCRIPTIONS)), 1), else_=0)).label('whiffs'))
            .select_from(pitch).join(game, g.game_pk == p.game_pk)
            .where(g.season == season, g.game_type == 'R',
                   p.batter_side.in_(('L','R')), p.zone.in_(ZONES),
                   func.upper(p.pitch_type).not_in(('', 'UN', 'IN')),
                   desc.in_(sorted(TRACKED_DESCRIPTIONS)))
            .group_by(p.batter_side, p.zone))


def comparison(cell, side_counts, reference):
    """Match the selected hitter's zone-specific side mix to league rates.

    Unknown side, missing reference or zero denominator -> no comparison.
    Actual counts and rates are not altered. Positive delta means higher rate.
    """
    out = {}
    for metric, numerator, denominator in (('swing_pct','swings','pitches'),
                                           ('whiff_pct','whiffs','swings')):
        total = cell[denominator]
        known = 0
        expected = 0.0
        for side in ('L','R'):
            n = side_counts.get(side, {}).get(denominator, 0)
            if not n:
                continue
            baseline = reference.get((side, cell['zone']))
            if baseline and baseline[denominator] > 0:
                known += n
                expected += n * baseline[numerator] / baseline[denominator]
        rate = expected / total if total and known == total else None
        out[metric] = {'league_rate':rate,
                       'delta':cell[numerator]/total-rate if rate is not None else None,
                       'matched_denominator':known}
    return out

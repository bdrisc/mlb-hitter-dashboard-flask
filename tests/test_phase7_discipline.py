"""Pure Phase 7 contracts and release-gate safety tests."""
import importlib.util
from datetime import date
from pathlib import Path
import sys
from types import ModuleType

import pytest

ROOT=Path(__file__).resolve().parents[1]
from app.services.phase3_analysis import validate_filters
from app.services.phase7_discipline import (
    location,eligible,score_rows,ZONE_HALF_WIDTH,MIN_REFERENCE_PITCHES,cluster_interval)
from tools.verify_phase7_decision_v11 import examine_freeze
from tools.evaluate_phase7_context_baseline import compare,spearman


def row(*,desc='called_strike',x=0,z=2.5,top=3.5,bot=1.5,balls=0,strikes=0,
        hand='R',swing=False,game=1):
    return {'game_pk':game,'game_date':date(2026,4,5),'plate_x':x,'plate_z':z,
            'sz_top':top,'sz_bot':bot,'description':desc,'is_swing':swing,
            'balls':balls,'strikes':strikes,'pitcher_throws':hand,
            'pitch_type':'FF','release_speed':97,'batter_side':'R','inning_half':'top',
            'home_team':'NYY','away_team':'BOS'}


def test_geometry_and_boundary_inclusive():
    assert location(row(x=ZONE_HALF_WIDTH))[0] is True
    assert location(row(x=ZONE_HALF_WIDTH+.001))[0] is False
    assert location(row(x=0,z=2.5))[1] is True
    assert location(row(x=0,z=3.3))[1] is False


def test_missing_location_not_outside():
    assert location(row(x=None)) is None
    assert location(row(top=1.4,bot=2)) is None
    assert location(row(top=20)) is None


def test_ordinary_pitch_excludes_auto_ball():
    assert eligible(row(desc='foul_tip'))
    assert not eligible(row(desc='automatic_ball'))
    assert not eligible(row(desc='pitchout'))


def test_reference_leave_hitter_out_and_denominators():
    rows=[row(x=0,swing=False,game=10),row(x=1.5,desc='swinging_strike',swing=True,game=10),
          row(x=None,game=10),row(x=0,game=11),row(desc='automatic_ball',game=11)]
    context={(0,0,'R'):(1000,410)}
    result=score_rows(rows,context,season=2026,mlbam_id=592450,filters=validate_filters(season=2026))
    s=result['sample'];c=result['empirical_expected_zone'];o=result['observed']
    assert (s['selected_pitches'],s['ordinary_pitches'],s['located_pitches'])==(5,4,3)
    assert o['zone_pct']==pytest.approx(66.667,abs=.001)
    assert o['chase_pct']==100
    assert o['chases']==1 and o['outside_pitches']==1
    assert c['matched_pitches']==3 and c['expected_zone_pct']==41.
    assert c['observed_zone_pct_matched']==pytest.approx(66.667,abs=.001)
    assert c['expected_minus_observed_pp']==pytest.approx(-25.667,abs=.001)
    assert c['approx_95_ci_pp'] is None
    assert result['by_count'][0]['expected_zone_pct_matched']==41.0
    assert result['by_count'][0]['context_gap_pp']==pytest.approx(-25.667,abs=.001)
    assert result['models']['decision_plus']['status']=='NOT_RELEASED'
    assert result['models']['respected_plus']['status']=='NOT_PROMOTED'


def test_insufficient_context_cell_withheld():
    result=score_rows([row()],{(0,0,'R'):(MIN_REFERENCE_PITCHES-1,40)},
                      season=2025,mlbam_id=100,filters=validate_filters(season=2025))
    assert result['empirical_expected_zone']['expected_zone_pct'] is None
    assert result['empirical_expected_zone']['expected_minus_observed_pp'] is None


def test_filters_apply_before_observed_rates():
    rows=[row(x=0,balls=0,strikes=0,game=1),row(x=1.3,balls=1,strikes=2,game=2)]
    res=score_rows(rows,{(0,0,'R'):(1000,500)},season=2025,mlbam_id=100,
                   filters=validate_filters(season=2025,count='0-0'))
    assert res['sample']['selected_pitches']==1
    assert res['observed']['zone_pct']==100
    assert res['by_count'][0]['count']=='0-0'


def test_empty_filtered_sample_has_no_fabricated_scores():
    res=score_rows([row()],{},season=2025,mlbam_id=100,
                   filters=validate_filters(season=2025,count='3-2'))
    assert res['observed']['zone_pct'] is None
    assert res['empirical_expected_zone']['expected_zone_pct'] is None
    assert not res['by_count']


def test_game_cluster_is_conservative_on_small_samples():
    assert cluster_interval({i:(12,5.,3) for i in range(15)},seed=42) is None
    ci=cluster_interval({i:(12,6.,3) for i in range(20)},seed=42)
    assert ci==[25.,25.]


def test_missing_decision_freeze_is_safe_and_non_destructive(tmp_path):
    result=examine_freeze(tmp_path)
    assert result['status']=='DECISION_PLUS_BLOCKED_MISSING_FROZEN_ARTIFACTS'
    assert not result['model_scores_released']


def test_research_comparison_cannot_promote_respected():
    rows=[]
    for i in range(50):
        for y in (2025,2026):
            rows.append({'batter':i,'year':y,'located':500,'pa':150,'context_coverage':1.,
                         'zone_pct':40+(i%9)*.5+(y-2025),
                         'context_gap_pp':(i%17)*.25+(y-2025)*.1})
    result=compare(rows,draws=200)
    assert result['status']=='PHASE7_SIMPLE_CONTEXT_PERSISTENCE_RESEARCH_ONLY'
    assert result['matched_hitters']==50 and result['respected_plus_promoted'] is False


def test_corr_rank_basics():
    assert spearman([1,2,3],[1,2,3])==pytest.approx(1.)
    assert spearman([1,2,3],[3,2,1])==pytest.approx(-1.)


def test_browser_and_api_contract_static():
    api=(ROOT/'app'/'blueprints'/'api.py').read_text(encoding='utf-8')
    dash=(ROOT/'app'/'templates'/'hitter_dashboard.html').read_text(encoding='utf-8')
    js=(ROOT/'app'/'static'/'hitter_phase7.js').read_text(encoding='utf-8')
    assert '/decision-quality' in api and 'validate_filters' in api
    assert 'decision-quality-section' not in dash and 'hitter_phase7.js' not in dash
    assert 'discipline-stats' in dash and 'phase7_scores' in api
    assert 'hitter:profile-ready' in js
    assert 'not Respected+' in js
    assert 'NOT_RELEASED' not in js or 'Decision+' in js

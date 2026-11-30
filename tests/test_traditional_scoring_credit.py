"""Actual game reconciliation fixtures; pure computations, no DB writes."""
import json
from pathlib import Path
import pytest
from app.services.hitter_stats import compute
from app.services.traditional_scoring import (
    OUTCOME_COUNTS, key, load_ledger, correct_rows, apply_full_season_credit, verify_event,
)
from app.services.phase3_analysis import build_analysis, validate_filters

CASES=json.loads((Path(__file__).parent/'data/traditional_scoring_games.json').read_text(encoding='utf-8'))
RAW={key(row):row for p in CASES for g in p['games'] for row in g['rows']}

@pytest.mark.parametrize('player',CASES,ids=[p['name'] for p in CASES])
def test_official_game_counts(player):
    for game in player['games']:
        year=player['season']; raw=game['rows']
        fixed=correct_rows(raw,year)
        physical=compute(fixed,season=year)
        before={k:physical[k] for k in ('discipline','contact_quality','bat_tracking','expected')}
        corrected=apply_full_season_credit(physical,fixed,year,player['mlbam_id'],lambda e:RAW.get(key(e)))
        assert all(corrected['counts'][k]==game['official'][k] for k in OUTCOME_COUNTS)
        assert corrected['counts']['pitches']==len(raw)
        assert all(corrected[k]==v for k,v in before.items())

def test_row_corrections_exact_keys_and_measured_fields():
    entries=load_ledger()['row_corrections']
    assert len(entries)==10
    for e in entries:
        raw={**RAW[key(e)],'launch_speed':99.,'bat_speed':75.,'launch_angle':20.}
        fixed=correct_rows([raw],e['season'])[0]
        assert key(raw)==key(fixed)
        assert raw['events']==e['old_event'] and fixed['events']==e['new_event']
        assert fixed['_official_no_ab']==e['no_ab']
        assert all(fixed[k]==raw[k] for k in ('launch_speed','bat_speed','launch_angle','description'))
        unrelated={**raw,'pitch_number':raw['pitch_number']+100}
        assert correct_rows([unrelated],e['season'])[0]==unrelated

def test_wrong_source_event_fails_closed():
    e=load_ledger()['row_corrections'][0]
    with pytest.raises(ValueError):verify_event({**RAW[key(e)],'events':'walk'},e)
    with pytest.raises(ValueError):verify_event(None,e)

def test_special_no_ab_excluded_from_actual_and_expected_denominators():
    e=next(e for e in load_ledger()['row_corrections'] if e['no_ab'])
    row={**RAW[key(e)],'launch_speed':99.,'launch_angle':20.,
         'estimated_ba_using_speedangle':.8,'estimated_slg_using_speedangle':1.2,
         'estimated_woba_using_speedangle':.9,'woba_denom':1.}
    fixed=compute(correct_rows([row],e['season']),season=e['season'])
    assert fixed['counts']['pa']==1 and fixed['counts']['ab']==0
    assert fixed['counts']['bbe']==1
    assert fixed['traditional']['woba_fg_weights']['denominator']==0
    assert all(fixed['expected'][k]['denominator']==0 for k in ('xba','xslg','xwoba'))

def test_strikeout_transfer_never_changes_pitch_groups():
    e=load_ledger()['strikeout_transfers'][0];year=e['season']
    row={**RAW[key(e)],'pitcher_throws':'R','batter_side':'R','bat_speed':77.}
    report=build_analysis([row],season=year,filters=validate_filters(season=year))
    apply_full_season_credit(report['stats'],[row],year,e['batter_id'],lambda _:row)
    assert report['stats']['counts']['pa']==0
    assert report['stats']['counts']['pitches']==1
    assert report['group_totals']['pa_ended']==1
    assert report['stats']['discipline']['whiff_pct']['numerator']==1
    assert report['stats']['bat_tracking']['avg_bat_speed']['value']==77.
    filtered=build_analysis([row],season=year,filters=validate_filters(season=year,pitcher_hand='R'))
    assert filtered['stats']['counts']['pa']==1
    assert 'official_batting_credit' not in filtered['stats']

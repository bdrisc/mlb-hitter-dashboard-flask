from app.services.hitter_stats import compute
from app.services.savant_expected import apply_published_expected
from app.services.phase3_analysis import build_analysis,validate_filters

def p(event,**kw):return dict(dict(events=event,description='hit_into_play',pitch_type='FF',pitcher_throws='R',is_bbe=True),**kw)

def test_independent_contact_fields_and_noncontact():
    rows=[p('double',estimated_ba_using_speedangle=.4,estimated_woba_using_speedangle=.6),p('strikeout',description='swinging_strike',is_bbe=False),p('walk',description='ball',is_bbe=False,woba_value=.7),p('hit_by_pitch',description='hit_by_pitch',is_bbe=False,woba_value=.72),p('sac_fly',estimated_woba_using_speedangle=.3),p('intent_walk'),p('sac_bunt'),p('catcher_interf')]
    d=compute(rows,season=2025)['expected']
    assert d['xba']['value']==.2 and d['xslg']['value']==0
    assert d['xba']['contact_actual_fallback']==0 and d['xslg']['contact_missing_omitted']==1 and d['xslg']['denominator']==1
    assert d['xwoba']['value']==round((.6+.7+.72+.3)/5,6)
    assert d['xwoba']['denominator']==5

def test_snapshot_preserves_local_values_and_does_not_change_groups():
    rows=[p('single',estimated_ba_using_speedangle=.3,estimated_slg_using_speedangle=.4,estimated_woba_using_speedangle=.35)]
    a=build_analysis(rows,season=2025,filters=validate_filters(season=2025))
    snap={'seasons':{'2025':{'source_url':'source','sha256':'hash','players':{'1':{'pa':1,'xba':.32,'xslg':.42,'xwoba':.37}}}}}
    apply_published_expected(a['stats'],1,2025,snapshot=snap)
    assert a['stats']['expected']['xba']['value']==.32
    assert a['stats']['expected']['xba']['calculated']['value']==.3
    assert a['groups'][0]['expected']['xba']['value']==.3
    b=build_analysis(rows,season=2025,filters=validate_filters(season=2025,pitcher_hand='R'))
    assert not b['is_full_season'] and b['stats']['expected']['xba']['value']==.3

def test_no_eligible_denominator_and_noncontact_only():
    assert all(m['value'] is None and m['status']=='not_available' for m in compute([],season=2025)['expected'].values())
    d=compute([p('strikeout',description='swinging_strike',is_bbe=False)],season=2025)['expected']
    assert all(m['value']==0 for m in d.values())

def test_csv_parser_preserves_nulls_and_rejects_duplicates():
    import pytest
    from tools.sync_savant_expected import parse_csv
    body='player_id,pa,est_ba,est_slg,est_woba\n'+''.join(f'{i},10,.200,.350,.300\n' for i in range(1,400))+'400,1,,,.100\n'
    records=parse_csv(body.encode(),2025)
    assert len(records)==400 and records['400']['xba'] is None and records['400']['xwoba']==.1
    with pytest.raises(ValueError,match='duplicate'):parse_csv((body+'400,2,.1,.2,.3\n').encode(),2025)

def test_published_missing_metric_keeps_calculation():
    d=compute([p('single',estimated_ba_using_speedangle=.3)],season=2026)
    snap={'seasons':{'2026':{'source_url':'url','sha256':'hash','players':{'2':{'pa':1,'xba':None,'xslg':.6,'xwoba':.4}}}}}
    apply_published_expected(d,2,2026,snapshot=snap)
    assert d['expected']['xba']['value']==.3
    assert d['expected']['xba']['source']=='calculated_statcast'
    assert d['expected']['xslg']['value']==.6


def test_measured_contact_denominators_and_legacy_replay():
    from app.services.hitter_stats import compute_legacy_expected
    rows=[p('home_run'),p('field_out',estimated_ba_using_speedangle=.2,estimated_slg_using_speedangle=.3,estimated_woba_using_speedangle=.25),p('strikeout'),p('walk',woba_value=.7)]
    new=compute(rows,season=2026); old=compute_legacy_expected(rows,season=2026)
    assert new['counts']==old['counts'] and new['traditional']==old['traditional']
    assert [new['expected'][k]['value'] for k in ('xba','xslg','xwoba')]==[.1,.15,round(.95/3,6)]
    assert old['expected']['xslg']['value']==round(4.3/3,6)
    assert all(m['contact_missing_omitted']==1 for m in new['expected'].values())


def test_valid_zero_is_not_missing_and_invalid_values_are_omitted():
    rows=[p('field_out',estimated_ba_using_speedangle=0,estimated_slg_using_speedangle=0,estimated_woba_using_speedangle=0),p('single',estimated_ba_using_speedangle=2,estimated_slg_using_speedangle=-1,estimated_woba_using_speedangle=float('nan'))]
    d=compute(rows,season=2025)['expected']
    assert all(m['value']==0 and m['denominator']==1 and m['contact_missing_omitted']==1 for m in d.values())


def test_sac_fly_and_noncontact_expected_denominators():
    rows=[p('sac_fly'),p('walk',woba_value=.7),p('hit_by_pitch',woba_value=.72),p('intent_walk'),p('sac_bunt'),p('catcher_interf')]
    d=compute(rows,season=2025)['expected']
    assert d['xba']['value'] is None and d['xslg']['value'] is None
    assert d['xwoba']['value']==.71 and d['xwoba']['denominator']==2 and d['xwoba']['contact_missing_omitted']==1

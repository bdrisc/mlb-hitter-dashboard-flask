from tools.audit_phase8_local import query_count, rate_errors, percentile
from tools.phase8_fingerprint import canonical, digest_rows, compare
from datetime import date
import pytest


def test_independent_filters():
    a={'inning_half':'Top','home_team':'BOS','away_team':'NYY','pitcher_throws':'L','batter_side':'R','balls':0,'strikes':2,'game_date':date(2026,6,1),'pitch_type':'FF','release_speed':100}
    b=dict(a,inning_half='Bot',pitch_type='ST',release_speed=None)
    assert query_count([a,b],{'team':'NYY','home_away':'away','count':'0-2','pitcher_hand':'L','group_by':'velocity','bucket':'ge100'})==1
    assert query_count([a,b],{'group_by':'families','bucket':'Breaking Balls'})==1
    assert query_count([a,b],{'group_by':'types','bucket':'ST','opponent':'NYY'})==1
    assert query_count([a,b],{'group_by':'velocity','bucket':'missing'})==1
    assert query_count([a,b],{'date_to':'2026-05-31'})==0


def test_rate_errors_detect_null_and_arithmetic():
    obj={k:{} for k in ('discipline','traditional','power','batted_ball','contact_quality')}
    obj['discipline']['swing_pct']={'value':.25,'numerator':1,'denominator':4}
    assert not rate_errors(obj)
    obj['discipline']['swing_pct']['value']=.3
    assert rate_errors(obj)
    obj['discipline']['swing_pct']={'value':0,'numerator':0,'denominator':0}
    assert rate_errors(obj)


def test_fingerprint_canonical_and_difference():
    a=digest_rows([(1,{'b':2,'a':1},date(2026,1,1),-0.0)])
    b=digest_rows([(1,{'a':1,'b':2},date(2026,1,1),0.0)])
    assert a==b
    c=digest_rows([(2,{'a':1,'b':2},date(2026,1,1),0.0)])
    one={'schema_version':1,'tables':{'pitches':a},'assets':{}}
    two={'schema_version':1,'tables':{'pitches':c},'assets':{}}
    assert compare(one,one)['status']=='PHASE8_FINGERPRINT_MATCH'
    assert compare(one,two)['differences']==['tables/pitches']
    with pytest.raises(ValueError):canonical(float('nan'))


def test_percentile_nearest_rank():
    assert percentile([1,2,3,4,5],.95)==5
    assert percentile([], .95) is None

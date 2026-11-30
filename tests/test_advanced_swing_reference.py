import hashlib
import pytest
from tools.audit_advanced_swing_reference import load_csv,compare,scope_check,FIELDS,CANDIDATES

def test_exact_header_and_hash(tmp_path):
    p=tmp_path/'source.csv';raw=b'id,side,competitive_swings,attack_angle,swing_tilt,attack_direction,avg_intercept_y_vs_batter\n10,L,100,10,30,-5,25\n';p.write_bytes(raw);meta={'sha256':hashlib.sha256(raw).hexdigest(),'rows':1}
    r=load_csv(p,meta,'L',1);assert r['10']['tilt']==30 and r['10']['count']==100
    with pytest.raises(ValueError):load_csv(p,meta,'R',1)
    p.write_bytes(raw+b'\n')
    with pytest.raises(ValueError):load_csv(p,meta,'L',1)

def test_candidate_and_count():
    source={'10':dict(attack_angle=10,tilt=30,attack_direction=-5,contact_y=25,count=90,side='L')}
    profile={'10':{'diagnostics':{'competitive':89},'candidates':{c:{f:{'n':100 if c=='installed' else 90,'value':source['10'][f]+(1 if c=='installed' else 0)} for f in FIELDS} for c in CANDIDATES}}}
    r=compare(profile,source);assert r['metrics']['100_plus_measured']['installed']['tilt']['mae']==1
    assert r['metrics']['100_plus_measured']['competitive']['tilt']['mae']==0
    assert r['competitive_count']['all']['mae']==1

def test_scope_sum_not_dominant():
    def r(n,v,side):return {'count':n,'side':side,**{f:v for f in FIELDS}}
    d=scope_check({'all':{'10':r(100,12,'R')},'L':{'10':r(40,15,'L')},'R':{'10':r(60,10,'R')}})
    assert d['all_vs_sum_side_counts']['exact']==1 and d['all_vs_reported_side_count']['mae']==40
    assert d['all_vs_count_weighted_side_means']['tilt']['mae']==0

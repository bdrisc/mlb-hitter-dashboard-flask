import pytest
from app.services.swing_mechanics import tracked_profile,measured,ADVANCED_FIELDS,TRACKING_FIELDS
from app.services.competitive_swings import annotate_competitive
from app.services.savant_advanced_swing import published_advanced,validate_record
from tools.verify_advanced_swing import population_errors,compare_summary

def test_competitive_metrics_and_fixed_eligibility():
    rows=[]
    for i in range(10):
        row={'description':'foul','bat_speed':60+i,'pitcher_throws':'L' if i==0 else 'R','batter_side':'R','game_date':'2026-04-01'}
        row.update({TRACKING_FIELDS[f]:float(i) for f in ADVANCED_FIELDS});rows.append(row)
    rows[1]['swing_path_tilt']=None
    rows[2]['attack_angle']=None
    t=tracked_profile(rows,2026);m=t['overall']['metrics']
    assert t['overall']['competitive_swings']==9
    assert m['attack_direction']['value']==5 and m['attack_direction']['included']==9
    assert m['tilt']['value']==5.5 and m['tilt']['included']==8 and m['tilt']['measured']==9
    assert m['attack_angle']['included']==8
    assert m['contact_x']['value']==m['contact_y']['value']==5
    assert t['vs_pitcher_hand']['L']['metrics']['attack_angle']['value'] is None
    assert not population_errors(t)
    assert not population_errors(tracked_profile(annotate_competitive(rows)[:1],2026))
    assert measured('tilt',182) is None
    assert measured('tilt',30)==30

def test_published_separate_and_no_contact_x():
    record={'count':4,'attack_angle':12.,'tilt':30.,'attack_direction':-5.,'contact_y':26.}
    snapshot={'seasons':{'2026':{'players':{'1':record},'source_url':'https://example.invalid/?gameType=Regular&batSide=&csv=true','sha256':'a'*64}}}
    out=published_advanced(1,2026,is_full_season=True,snapshot=snapshot)
    assert out['competitive_swings']==4
    assert out['metrics']['attack_direction']['value']==-5
    assert out['metrics']['attack_angle']['denominator'] is None
    assert 'contact_x' not in out['metrics']
    assert published_advanced(1,2026,is_full_season=False,snapshot=snapshot)=={'status':'not_applicable_filtered_scope'}
    assert published_advanced(2,2026,is_full_season=True,snapshot=snapshot)=={'status':'not_published'}
    with pytest.raises(ValueError):validate_record(dict(record,tilt=float('nan')))

def test_reference_compare_rejects_wrong_counts_and_values():
    t=tracked_profile([{'description':'foul','bat_speed':80,'attack_angle':10}],2026)['overall']
    p={'diagnostics':{'pitches':1,'swings':1,'competitive':1},'candidates':{'competitive':{f:{'n':int(f=='attack_angle'),'value':10 if f=='attack_angle' else None} for f in ADVANCED_FIELDS}}}
    assert not compare_summary(t,p)
    p['candidates']['competitive']['attack_angle']['value']=11
    assert compare_summary(t,p)==['attack_angle']


def test_snapshot_source_hash_and_counts(tmp_path,monkeypatch):
    import hashlib
    from tools import prepare_advanced_swing_snapshot as builder
    meta={}
    for side,n,angle in [('all',5,12),('L',2,15),('R',3,10)]:
        raw=("id,side,competitive_swings,attack_angle,swing_tilt,attack_direction,avg_intercept_y_vs_batter\n"
             f"1,{'R' if side=='all' else side},{n},{angle},30,-5,26\n").encode()
        (tmp_path/f'savant_swing_path_2025_{side}.csv').write_bytes(raw)
        meta[side]={'rows':1,'sha256':hashlib.sha256(raw).hexdigest(),'url':'https://example.invalid/?gameType=Regular&batSide=&csv=true'}
    monkeypatch.setattr(builder,'SOURCES',{'2025':meta})
    monkeypatch.setattr(builder,'EXPECTED_TWO_SIDE',{'2025':1})
    prior={'seasons':{'2025':{'players':{'1':{'competitive_swings':5}}}}}
    out=builder.build(tmp_path,prior)
    assert out['seasons']['2025']['players']['1']['attack_angle']==12
    prior['seasons']['2025']['players']['1']['competitive_swings']=6
    with pytest.raises(ValueError,match='published count mismatch'):builder.build(tmp_path,prior)
    prior['seasons']['2025']['players']['1']['competitive_swings']=5
    (tmp_path/'savant_swing_path_2025_R.csv').write_bytes(b'bad')
    with pytest.raises(ValueError,match='Changed source bytes'):builder.build(tmp_path,prior)

from app.services.savant_bat_tracking import published_tracking, full_scope, load_snapshot
from app.services.phase3_analysis import validate_filters
import pytest

@pytest.mark.parametrize('filter_key,value',[('pitcher_hand','R'),('batter_side','L'),('count','0-0'),('date_from','2025-06-01'),('date_to','2025-06-30'),('team','NYY'),('opponent','BOS'),('home_away','home'),('bucket','Fastballs')])
def test_scope(filter_key,value):
    filters=validate_filters(season=2025)
    assert full_scope(filters)
    filters[filter_key]=value
    assert not full_scope(filters)
    assert published_tracking(518692,2025,is_full_season=full_scope(filters))=={'status':'not_applicable_filtered_scope'}

def test_snapshot_full_season_and_missing():
    s=load_snapshot()
    assert [len(s['seasons'][str(y)]['players']) for y in (2025,2026)]==[671,660]
    p=published_tracking(518692,2025,is_full_season=True)
    assert p['status']=='published_full_season'
    assert p['competitive_swings']==1088
    assert p['metrics']['avg_bat_speed']['value']==69.835693704
    assert p['metrics']['fast_swing_pct']['value']==pytest.approx(.08363970588235295)
    assert p['metrics']['avg_swing_length']['denominator'] is None
    assert published_tracking(642020,2025,is_full_season=True)['status']=='not_published'

def test_group_mode_without_bucket_is_full_season():
    for mode in ('families','types','velocity'):
        assert full_scope(validate_filters(season=2026,group_by=mode))

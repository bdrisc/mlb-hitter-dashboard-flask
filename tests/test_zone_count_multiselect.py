from copy import deepcopy
import pytest
from app.services.phase3_analysis import validate_filters,_selected,bucket_available
from app.services.savant_bat_tracking import full_scope
from app.services.swing_mechanics import model_scope_allowed
from app.blueprints.main import compact_explorer_profile


def test_multi_select_intersection_and_scope():
    f=validate_filters(season=2026,count='1-0,0-0,1-0',zones='14,1,5,1')
    assert f['count']=='0-0,1-0' and f['zones']=='1,5,14'
    for balls,strikes,zone,expected in [(0,0,1,True),(1,0,14,True),(1,0,5,True),(2,0,5,False),(0,0,2,False),(0,0,None,False)]:
        assert _selected(dict(balls=balls,strikes=strikes,zone=zone),f)==expected
    assert not full_scope(f) and not model_scope_allowed(f)
    assert not full_scope(validate_filters(season=2026,zones='1'))
    assert not model_scope_allowed(validate_filters(season=2026,zones='1'))
    assert full_scope(validate_filters(season=2026))


def test_invalid_selections_and_empty_group():
    for kw in (dict(zones='10'),dict(zones='1,'),dict(count='4-0'),dict(count='0-0,,1-0')):
        with pytest.raises(ValueError):validate_filters(season=2026,**kw)
    rows=[dict(pitch_type='FF')]
    assert bucket_available(rows,[],validate_filters(season=2026,zones='1',group_by='types',bucket='FF'))
    assert not bucket_available(rows,[],validate_filters(season=2026,zones='1',group_by='types',bucket='SL'))


def test_compact_profile_changes_two_real_ranges_only():
    ranges = "b[1]>=10&&b[1]<=50; b[1]>=10&&b[1]<=50; Hard Contact at 10–50° LA; 10–50° Air Contact Pulled"
    ev_card = "[`${p.ev.toFixed(1)} mph`,'Average Exit Velocity'],"
    other_card = "[fmt(p.actual),'Observed Fixed-Weight wOBAcon']"
    source = ranges + "; " + ev_card + other_card
    updated=compact_explorer_profile(source)
    assert updated.count('b[1]>=20&&b[1]<=40')==2
    assert 'Hard Contact at 20–40° LA' in updated and '20–40° Air Contact Pulled' in updated
    assert '10–50°' not in updated
    assert ev_card not in updated and 'Average Exit Velocity' not in updated
    assert other_card in updated
    for invalid in ('unexpected source', ranges, source + ev_card):
        with pytest.raises(ValueError):compact_explorer_profile(invalid)


def test_multi_select_flask_endpoint_parity(app,client):
    from datetime import date
    from app.extensions import db
    from app.models import Game, HitterSeason, Pitch, Player
    from app.services.pitch_families import pitch_family
    from app.services.statcast_definitions import SWING, WHIFF, CONTACT
    with app.app_context():
        db.session.add_all([Player(mlb_id=592450,player_name='Fixture Hitter',bats='R',throws='R'),
                            Player(mlb_id=2,player_name='Fixture Pitcher',bats='R',throws='R'),
                            Game(game_pk=157,game_date=date(2026,4,13),season=2026,game_type='R',home_team='NYY',away_team='BOS'),
                            HitterSeason(mlb_id=592450,season=2026,source='fixture')])
        for i,(balls,strikes,zone,pt,desc,event) in enumerate([
            (0,0,1,'FF','called_strike',None),
            (1,0,5,'SL','hit_into_play','single'),
            (2,0,1,'FF','ball',None),
            (0,0,12,'SL','foul',None),
            (1,0,None,'FF','ball',None),
        ],1):
            db.session.add(Pitch(pitch_id=f'multi_{i}',game_pk=157,at_bat_number=i,pitch_number=1,
                pitcher_id=2,batter_id=592450,balls=balls,strikes=strikes,zone=zone,pitch_type=pt,
                pitch_family=pitch_family(pt),batter_side='R',pitcher_throws='R',inning_half='Bot',
                description=desc,events=event,is_swing=desc in SWING,is_whiff=desc in WHIFF,
                is_contact=desc in CONTACT,
                release_speed=95,bat_speed=77 if desc in ('foul','hit_into_play') else None,
                swing_length=7 if desc in ('foul','hit_into_play') else None,is_bbe=bool(event)))
        db.session.commit()
    def call(name,suffix):
        r=client.get(f'/api/v1/hitters/592450/{name}?season=2026'+suffix)
        assert r.status_code==200,r.json
        return r.json
    for suffix,expected in [('&zones=1,5&count=0-0,1-0',2),('&zones=1',2),('&count_group=ahead',3),('&count_group=even',2),
                            ('&count=0-0,1-0',4),('&zones=1,5&count=0-0,1-0&group_by=types&bucket=SL',1),
                            ('&zones=5&group_by=types&bucket=FF',0)]:
        a=call('analysis',suffix);v=call('visuals',suffix);m=call('swing-mechanics',suffix);q=call('decision-quality',suffix)
        assert a['selected_pitches']==v['sample']['pitch_rows']==m['bat_tracking']['overall']['pitches']==q['sample']['selected_pitches']==expected
        assert not a['is_full_season']
        assert a['published_fangraphs']['status']=='not_applicable_filtered_scope'
        assert m['published_bat_tracking']['status']=='not_applicable_filtered_scope'
        assert m['published_advanced_swing']['status']=='not_applicable_filtered_scope'
        assert m['published_swing_plus']['status']=='not_applicable_filtered_scope'
        assert sum(b['pitches'] for b in v['by_count'])==expected
    a=call('analysis','&zones=5&count=1-0')
    assert a['stats']['counts']['pa']==1 and a['stats']['counts']['h']==1
    assert client.get('/api/v1/hitters/592450/analysis?season=2026&zones=10').status_code==400



@pytest.mark.parametrize('group,counts', [
    ('ahead','1-0,2-0,2-1,3-0,3-1'),
    ('behind','0-1,0-2,1-2'),
    ('even','0-0,1-1,2-2'),
    ('two_strikes','0-2,1-2,2-2,3-2'),
])
def test_hitter_count_groups(group, counts):
    selected=validate_filters(season=2026,count_group=group)
    assert selected==validate_filters(season=2026,count=counts)
    for balls in range(4):
        for strikes in range(3):
            row={'balls':balls,'strikes':strikes}
            assert _selected(row,selected)==(f'{balls}-{strikes}' in counts.split(','))
    with pytest.raises(ValueError):
        validate_filters(season=2026,count_group=group,count='0-0')
    assert not full_scope(selected)
    assert not model_scope_allowed(selected)


def test_invalid_count_group():
    with pytest.raises(ValueError):
        validate_filters(season=2026,count_group='unknown')

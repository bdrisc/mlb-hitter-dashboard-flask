from datetime import date
from urllib.parse import urlparse,parse_qs
import pytest
from tools.audit_contact_source_flags import query,parse,calculate,comparison

def test_flags():
    q=parse_qs(urlparse(query(2025,'sweet',date(2025,4,1),date(2025,4,2))).query)
    assert q['hfGT']==['R|'] and q['hfSea']==['2025|']
    assert q['hfFlag']==[r'is\.\.hit\.\.into\.\.play|is\.\.launch\.\.angle\.\.sweetspot|']
    assert q['type']==['details']

HEADER='game_pk,at_bat_number,pitch_number,batter,pitcher,game_date,game_type,description,events,bb_type,launch_speed,launch_angle,launch_speed_angle,pitch_type,des\n'
ROW='1,2,3,4,5,2025-04-01,R,hit_into_play,single,line_drive,98,8,3,FF,hit\n'

def test_parse():
    rows=parse((HEADER+ROW).encode(),2025,date(2025,4,1),date(2025,4,2));assert rows[(1,2,3,4,5)]['launch_speed']==98
    with pytest.raises(ValueError):parse((HEADER+ROW+ROW).encode(),2025,date(2025,4,1),date(2025,4,2))
    with pytest.raises(ValueError):parse((HEADER+ROW.replace(',R,',',P,')).encode(),2025,date(2025,4,1),date(2025,4,2))
    with pytest.raises(ValueError):parse(b'<html>oops</html>',2025,date(2025,4,1),date(2025,4,2))

def test_distinct_denominators():
    keys=[(1,i,1,4,5) for i in range(4)]
    rows=dict(zip(keys,[dict(launch_speed=e,launch_angle=a,launch_speed_angle=q,bb_type=t) for e,a,q,t in [(100,8,6,'line_drive'),(30,15,1,'ground_ball'),(None,None,None,None),(90,32,3,'fly_ball')]]))
    s=calculate(rows,{keys[1]},{keys[1],keys[3]})
    assert s['bbe']==4 and s['avg_ev']==95 and s['avg_la']==20
    assert s['hard_hit_pct']==.25 and s['barrel_pct']==.25 and s['sweet_spot_pct']==.5
    assert s['sweet_measured_pct']==pytest.approx(2/3)
    assert s['ev90']==99

def test_comparison():
    r=[{'id':1,'fresh':{'sweet_spot_pct':.3},'published':{'statcast':{'sweet_spot_pct':.3}}}]
    assert comparison(r,'statcast',{'sweet_spot_pct':'sweet_spot_pct'})['sweet_spot_pct']['within']==1

def test_nonstandard_description_preserved_for_review():
    odd=ROW.replace('hit_into_play,single','foul,field_out')
    r=parse((HEADER+odd).encode(),2025,date(2025,4,1),date(2025,4,2))[(1,2,3,4,5)]
    assert r['description']=='foul' and r['events']=='field_out' and r['launch_speed']==98

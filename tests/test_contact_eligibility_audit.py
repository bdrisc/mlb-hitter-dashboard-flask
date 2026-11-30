import csv, io, json, sqlite3
from types import SimpleNamespace
from tools import audit_contact_eligibility as a

def row(i,ev,la,event='field_out',quality=2):
    return dict(game_pk=1,at_bat_number=i,pitch_number=1,batter_id=1,pitcher_id=2,description='hit_into_play',events=event,pitch_type='FF',is_bbe=True,bb_type='ground_ball',launch_speed=ev,launch_angle=la,launch_speed_angle=quality)

def test_boundaries_and_population():
    rows=[row(1,100,8),row(2,95,32),row(3,40,-20,'sac_bunt'),row(4,None,None,quality=None)]
    v,n=a.variants(rows,{})
    assert n==0 and 'text_nonbunt_measured' not in v
    assert v['all_measured']['sweet_spot_pct']==2/3
    assert v['sweet_strict_both']['sweet_spot_pct']==0
    assert v['all_bbe_rates']['hard_hit_pct']==.5
    assert v['exclude_sac_bunt']['avg_ev']==97.5

def test_complete_text_only():
    rows=[row(1,100,20),row(2,40,-20)]
    v,n=a.variants(rows,{a.key(rows[0]):False});assert n==1 and 'text_nonbunt_measured' not in v
    v,n=a.variants(rows,{a.key(rows[0]):False,a.key(rows[1]):True});assert n==2 and v['text_nonbunt_measured']['avg_ev']==100

def test_scan_duplicate_conflict(tmp_path):
    p=tmp_path/'data.csv';p.write_text('game_pk,at_bat_number,pitch_number,batter,pitcher,description,events,des\n1,1,1,1,2,hit_into_play,field_out,Batter bunts out\n1,1,1,1,2,hit_into_play,field_out,Batter flies out\n1,2,1,1,2,hit_into_play,single,Batter singles on a bunt ground ball\n',encoding='utf-8')
    texts,meta=a.scan_sources([p],{(1,1,1,1,2),(1,2,1,1,2)})
    assert texts=={(1,2,1,1,2):True} and meta['conflicting_keys']==1

def test_readonly(tmp_path,monkeypatch):
    db=tmp_path/'db.sqlite'; previous=tmp_path/'prev.json'; out=tmp_path/'out.json'
    baseline={'status':'CONTACT_QUALITY_AUDIT_COMPLETE','internal_failures':[],'seasons':{}}
    with sqlite3.connect(db) as c:
        c.execute('CREATE TABLE games(game_pk INTEGER,season INTEGER,game_type TEXT)');c.execute('CREATE TABLE hitter_seasons(mlb_id INTEGER,season INTEGER)');c.execute('CREATE TABLE pitches('+','.join(a.FIELDS)+')')
        for y in (2025,2026):
            r=row(1,100,20);r['game_pk']=y
            c.execute('INSERT INTO games VALUES(?,?,?)',(y,y,'R'));c.execute('INSERT INTO hitter_seasons VALUES(?,?)',(1,y));c.execute('INSERT INTO pitches VALUES('+','.join('?' for _ in a.FIELDS)+')',tuple(r[k] for k in a.FIELDS))
            m=a.metrics([r]);baseline['seasons'][str(y)]={'records':[{'id':1,'name':'Test','installed':m,'published':{'statcast':m,'custom':m}}]}
    previous.write_text(json.dumps(baseline));before=db.read_bytes();monkeypatch.setattr(a,'EXPECTED',{2025:(1,1,1),2026:(1,1,1)})
    a.run(SimpleNamespace(database=db,previous=previous,output=out,cache_root=[])); result=json.loads(out.read_text());assert result['status']=='CONTACT_ELIGIBILITY_DIAGNOSTIC_COMPLETE';assert db.read_bytes()==before

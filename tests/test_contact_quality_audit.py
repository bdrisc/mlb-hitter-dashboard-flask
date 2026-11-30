from tools.audit_contact_quality import local, parse, summary

def row(i, **kw):
    return dict(game_pk=1,at_bat_number=i,pitch_number=1,batter_id=1,pitcher_id=2,description='hit_into_play',events='field_out',pitch_type='FF',is_bbe=True,bb_type='fly_ball',**kw)

def test_measured_denominators_and_quantile():
    rows=[row(1,launch_speed=95,launch_angle=8,launch_speed_angle=6),row(2,launch_speed=105,launch_angle=32,launch_speed_angle=5),row(3,launch_speed=None,launch_angle=None,launch_speed_angle=None)]
    r=local(rows,2025)
    assert not r['failures'];assert r['installed']['ev90']==104
    assert r['installed']['hard_hit_pct']==1 and r['installed']['barrel_pct']==.5
    assert r['variants']['all_bbe_denominator']['barrel_pct']==1/3
    assert r['denominators']['bbe']==3 and r['denominators']['bbe_ev']==2

def test_empty_and_one():
    assert not local([],2026)['failures']
    r=local([row(1,launch_speed=99,launch_angle=33,launch_speed_angle=4)],2026)
    assert not r['failures'] and r['installed']['ev90']==99

def test_parser_and_comparison():
    p,m=parse(b'player_id,year,attempts,avg_hit_speed,ev95percent,brl_percent,barrels\n1,2025,3,100,66.7,33.3,1\n2,2025,1,,.---,,\n',2025)
    assert p[1]['hard_hit_pct']==.667 and p[2]['avg_ev'] is None
    assert m['nonmissing']['avg_ev']==1
    rec={'id':1,'name':'A','installed':{'bbe':3,'hard_hit_pct':2/3},'published':{'statcast':p[1]}}
    assert summary([rec],'statcast','installed','hard_hit_pct')['within']==1

def test_readonly_two_seasons(tmp_path,monkeypatch):
    import sqlite3, json
    from types import SimpleNamespace
    from tools import audit_contact_quality as a
    db=tmp_path/'db.sqlite';out=tmp_path/'out.json'
    with sqlite3.connect(db) as c:
        c.execute('CREATE TABLE games(game_pk INTEGER, season INTEGER, game_type TEXT)')
        c.execute('CREATE TABLE players(mlb_id INTEGER, player_name TEXT)')
        c.execute('CREATE TABLE hitter_seasons(mlb_id INTEGER, season INTEGER)')
        c.execute('CREATE TABLE pitches('+','.join(k for k in a.FIELDS)+')')
        c.execute("INSERT INTO players VALUES(1,'A')")
        for y in a.YEARS:
            c.execute('INSERT INTO games VALUES(?,?,?)',(y,y,'R'));c.execute('INSERT INTO hitter_seasons VALUES(?,?)',(1,y))
            r=row(1,launch_speed=100,launch_angle=20,launch_speed_angle=6);r['game_pk']=y
            c.execute('INSERT INTO pitches VALUES('+','.join('?' for _ in a.FIELDS)+')',tuple(r[k] for k in a.FIELDS))
    monkeypatch.setattr(a,'EXPECTED',{y:(1,1,1) for y in a.YEARS})
    def fake(y,k,args):
        v=a.local([row(1,launch_speed=100,launch_angle=20,launch_speed_angle=6)],y)['installed'];return {1:v},{'synthetic':True}
    monkeypatch.setattr(a,'source',fake)
    before=db.read_bytes();a.run(SimpleNamespace(database=db,output=out,source_dir=tmp_path/'cache'))
    result=json.loads(out.read_text());assert result['status']=='CONTACT_QUALITY_AUDIT_COMPLETE';assert result['internal_failures']==[];assert db.read_bytes()==before

import json
import pytest
from tools.audit_traditional_woba import MLB_COUNTS,num
from tools.audit_traditional_game_reconciliation import counts,parse_log,totals,differences,feed_plays

def test_undefined_mlb_placeholder():
    assert num('.---') is None and num('---') is None

def test_game_log_counts_and_scope():
    raw_stat={v:0 for v in MLB_COUNTS.values()};raw_stat.update(hits=2,doubles=1,atBats=3,plateAppearances=3,totalBases=3)
    split={'season':'2026','gameType':'R','player':{'id':123},'game':{'gamePk':456},'stat':raw_stat}
    block={'type':{'displayName':'gameLog'},'group':{'displayName':'hitting'},'splits':[split]}
    raw=lambda:json.dumps({'stats':[block]}).encode()
    parsed=parse_log(raw(),2026,123)
    assert totals(parsed)['single']==1 and totals(parsed)['xbh']==1
    a=totals(parsed);b=dict(a,pa=4,ab=4,so=1)
    assert differences(a,b)=={'ab':-1,'pa':-1,'so':-1}
    split['gameType']='P'
    with pytest.raises(ValueError):parse_log(raw(),2026,123)
    split['gameType']='R';block['splits'].append(split)
    with pytest.raises(ValueError):parse_log(raw(),2026,123)

def test_feed_preserves_substitution_and_batter_play():
    play={'about':{'atBatIndex':4},'matchup':{'batter':{'id':123}},'result':{'eventType':'strikeout'},'playEvents':[{'type':'action','details':{'eventType':'offensive_substitution'},'replacedPlayer':{'id':789}}]}
    raw=json.dumps({'liveData':{'plays':{'allPlays':[play]}}}).encode()
    result=feed_plays(raw,{789})
    assert result[0]['atBatIndex']==4 and result[0]['actions'][0]['replacedPlayer']['id']==789

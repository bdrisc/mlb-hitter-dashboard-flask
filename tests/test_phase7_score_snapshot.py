import json
from app.services import phase7_scores as svc
from test_phase3_api import seed


def sample(tmp_path, monkeypatch):
    path=tmp_path/'scores.json';monkeypatch.setattr(svc,'SCORE_FILE',path)
    data={'schema':1,'scope':'full_season_retrospective_export','verification':{'export_aggregation':True,'respected_pitch_replay':True,'database_key_check':True,'decision_frozen_model_replayed':False},'models':{'decision_plus':{'2026':{'1':{'score':-.125,'qualified':True,'supported_pitches':350,'eligible_pitches':500,'games':25,'coverage_pct':70.,'interval':[-.2,-.05]},'2':{'score':None,'qualified':False}}},'respected_plus':{'2025':{'1':{'score':112.345,'qualified':True,'pitches':600,'pa':150,'reliability':.7,'interval':[100,125]}}}}}
    path.write_text(json.dumps(data));return path,data

def test_certified_full_season_scores(tmp_path,monkeypatch):
    sample(tmp_path,monkeypatch)
    assert svc.season_scores(1,2025)['respected_plus']['score']==112.345
    assert svc.season_scores(1,2025)['decision_plus']['status']=='season_unavailable'
    assert svc.season_scores(1,2026)['decision_plus']['score']==-.125
    assert svc.season_scores(2,2026)['decision_plus']['status']=='not_qualified'
    assert svc.season_scores(999,2026)['decision_plus']['status']=='hitter_unavailable'

def test_missing_or_uncertified_snapshot(tmp_path,monkeypatch):
    path,data=sample(tmp_path,monkeypatch);data['verification']['database_key_check']=False;path.write_text(json.dumps(data))
    assert svc.season_scores(1,2025)['respected_plus']['score'] is None
    path.unlink();assert svc.season_scores(1,2026)['decision_plus']['status']=='snapshot_unavailable'

def test_analysis_filters_do_not_relabel_snapshot(app,client,tmp_path,monkeypatch):
    sample(tmp_path,monkeypatch);seed(app)
    a=client.get('/api/v1/hitters/1/analysis?season=2025').json
    b=client.get('/api/v1/hitters/1/analysis?season=2025&count=0-0').json
    assert a['phase7_scores']==b['phase7_scores']
    assert b['phase7_scores']['respected_plus']['score']==112.345
    assert b['phase7_scores']['respected_plus']['scope']=='full_season'

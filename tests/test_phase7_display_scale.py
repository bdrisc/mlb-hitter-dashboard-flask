from statistics import mean, pstdev
import pytest
from app.services.phase7_scores import decision_display_index


def test_decision_index_center_scale_order_and_qualification():
    board={'1':{'qualified':True,'score':-0.5},'2':{'qualified':True,'score':0.0},'3':{'qualified':True,'score':0.5},'4':{'qualified':False,'score':999}}
    scores=[decision_display_index(board,board[k]['score']) for k in ('1','2','3')]
    assert scores==sorted(scores)
    assert mean(scores)==pytest.approx(100)
    assert pstdev(scores)==pytest.approx(10)
    assert scores[1]==100
    assert board['1']['score']==-0.5


def test_decision_index_no_reference_variation():
    assert decision_display_index({},0) is None
    assert decision_display_index({'1':{'qualified':True,'score':0}},0) is None
    assert decision_display_index({'1':{'qualified':True,'score':0},'2':{'qualified':True,'score':0}},0) is None

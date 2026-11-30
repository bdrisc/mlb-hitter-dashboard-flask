import pytest
from tools.audit_phase7_score_exports import reconcile_pitch_rows

K=(823192,83,2)
I=(2026,701852,683734)
OTHER=(123,4,5)
J=(2025,11,12)


def test_exact_documented_zone_exception():
    result=reconcile_pitch_rows([(*K,*I,1,1),(*OTHER,*J,1,0)],{K:I},{K:(*I,0),OTHER:(*J,0)})
    assert len(result)==1 and result[0]['game_pk']==823192
    assert result[0]['source_zone']==0 and result[0]['db_zone']==1


def test_clean_db_also_passes():
    assert reconcile_pitch_rows([(*K,*I,1,0)],{K:I},{K:(*I,0)})==[]


@pytest.mark.parametrize('rows,decision,respected',[
    ([(*OTHER,*J,1,1)],{}, {OTHER:(*J,0)}),
    ([(*K,*I,1,0)],{}, {K:(*I,1)}),
    ([(*K,2026,701853,683734,1,1)],{}, {K:(*I,0)}),
    ([(*K,*I,1,1)],{}, {K:(2026,701852,683735,0)}),
    ([(*K,*I,0,1)],{}, {K:(*I,0)}),
    ([],{}, {K:(*I,0)}),
    ([(*K,*I,1,1)],{}, {}),
    ([(*K,*I,1,0)],{K:(2026,701852,99)}, {K:(*I,0)}),
    ([(*K,*I,1,1),(*K,*I,1,1)],{}, {K:(*I,0)}),
    ([(*K,*I,1,1),(*OTHER,*J,1,1)],{}, {K:(*I,0),OTHER:(*J,0)}),
])
def test_unrecognized_discrepancies_fail(rows,decision,respected):
    with pytest.raises(ValueError):
        reconcile_pitch_rows(rows,decision,respected)

from app.services.contact_quality_reconciliation import contact_view,index,KEYS
from app.services.hitter_stats import compute
from tools.verify_contact_reconciliation import compare_metrics


def row(k,**kw):
    return dict(zip(KEYS,k))|dict(description='hit_into_play',events='field_out',is_bbe=True,pitch_type='FF',launch_speed=100,launch_angle=8,launch_speed_angle=6,bb_type='fly_ball')|kw


def test_official_boundary_flags():
    _,changes,bunts,sweets=index(2025)
    k=next(k for k in sweets if k not in changes and k not in bunts)
    a=row(k); b=row((k[0],999,999,k[3],k[4]))
    assert contact_view(a,2025)['_contact_sweet'] is True
    assert contact_view(b,2025)['_contact_sweet'] is False
    assert compute([a,b],season=2025)['contact_quality']['sweet_spot_pct']['value']==.5


def test_bunt_exclusion_not_rate_exclusion():
    _,changes,bunts,sweets=index(2026)
    k=next(k for k in bunts if k not in changes); other=next(k for k in sweets if k not in changes and k not in bunts)
    a=row(k,launch_speed=20,launch_angle=0,launch_speed_angle=1);b=row(other,launch_speed=100,launch_angle=20)
    d=compute([a,b],season=2026)
    assert d['counts']['bbe']==2 and d['denominators']['bunt_bbe']==1
    assert d['contact_quality']['avg_ev']['value']==100 and d['contact_quality']['ev90']['value']==100
    assert d['contact_quality']['hard_hit_pct']['value']==.5 and d['contact_quality']['barrel_pct']['value']==.5


def test_campbell_source_bbe_without_physical_contact():
    a=row((778319,6,3,692225,686752),description='swinging_strike',events='field_out',is_bbe=False,launch_speed=None,launch_angle=None,launch_speed_angle=None,bb_type=None,pitch_type='CH')
    d=compute([a],season=2025)
    assert d['counts']['bbe']==1 and d['counts']['ab']==1
    assert d['discipline']['whiff_pct']['value']==1 and d['contact_quality']['avg_ev']['value'] is None
    assert a['is_bbe'] is False


def test_all_21_catcher_interference_exclusions():
    n=0
    for year in (2025,2026):
        _,changes,_,_=index(year)
        for k,c in changes.items():
            if 'source' in c and c['source'] is None:
                a=row(k,**c['local']);before=a.copy();d=compute([a],season=year)
                assert d['counts']['bbe']==0 and d['counts']['ci']==1 and a==before;n+=1
    assert n==21


def test_changed_measurements_nonmutating():
    _,changes,_,_=index(2026)
    n=0
    for k,c in changes.items():
        if 'changes' not in c:continue
        a=row(k,**{f:p[0] for f,p in c['changes'].items()});before=a.copy();v=contact_view(a,2026)
        assert all(v[f]==p[1] for f,p in c['changes'].items()) and a==before;n+=1
    assert n==71

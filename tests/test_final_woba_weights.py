from app.services.hitter_stats import compute, FG_WOBA_WEIGHTS

def test_verified_final_2026_weights():
    assert FG_WOBA_WEIGHTS[2026]==dict(ubb=.698,hbp=.729,single=.890,double=1.261,triple=1.596,home_run=2.049)
    rows=[{'events':event,'description':'hit_into_play' if event in ('single','double','triple','home_run') else 'ball'} for event in ('walk','hit_by_pitch','single','double','triple','home_run','intent_walk','strikeout')]
    got=compute(rows,season=2026)['traditional']['woba_fg_weights']
    assert got['denominator']==7
    assert got['value']==round((.698+.729+.890+1.261+1.596+2.049)/7,6)

def test_2025_weights_unchanged():
    assert FG_WOBA_WEIGHTS[2025]==dict(ubb=.691,hbp=.722,single=.882,double=1.252,triple=1.584,home_run=2.037)

"""Read only a locally certified full-season retrospective snapshot, never fit models."""
from __future__ import annotations
from functools import lru_cache
from pathlib import Path
import json
from math import isfinite
from statistics import mean, pstdev

SCORE_FILE=Path(__file__).resolve().parents[1]/'research_data'/'phase7_scores.json'

@lru_cache(maxsize=2)
def _load(path,mtime,size):
    obj=json.loads(Path(path).read_text(encoding='utf-8'))
    v=obj.get('verification',{})
    if obj.get('schema')!=1 or obj.get('scope')!='full_season_retrospective_export' or not all(v.get(k) is True for k in ('export_aggregation','respected_pitch_replay','database_key_check')):
        raise ValueError('Uncertified score snapshot')
    return obj['models']

def decision_display_index(board, score):
    """Equal-weight qualified hitter index; never modify raw export scores."""
    values=[r['score'] for r in board.values() if r.get('qualified') and isinstance(r.get('score'),(int,float)) and isfinite(r['score'])]
    if len(values)<2:return None
    center,scale=mean(values),pstdev(values)
    if not isfinite(scale) or scale<=1e-12:return None
    return 100+10*(score-center)/scale


def season_scores(mlbam_id,season):
    try:
        st=SCORE_FILE.stat(); models=_load(str(SCORE_FILE),st.st_mtime_ns,st.st_size)
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        models=None
    out={}
    for key,years in [('decision_plus',(2026,)),('respected_plus',(2025,2026))]:
        base={'score':None,'scope':'full_season','status':'season_unavailable' if season not in years else 'snapshot_unavailable'}
        if season in years and models is not None:
            row=models.get(key,{}).get(str(season),{}).get(str(mlbam_id))
            if row is None:base['status']='hitter_unavailable'
            elif not row.get('qualified'):base['status']='not_qualified'
            elif isinstance(row.get('score'),(int,float)) and isfinite(row['score']):
                base.update(row);base['status']='retrospective_export'
                if key=='decision_plus':
                    base['display_index']=decision_display_index(models[key][str(season)],row['score'])
        out[key]=base
    return out

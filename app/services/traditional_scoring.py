"""Read-only official scoring overlay. Physical pitch identity never changes."""
from __future__ import annotations
from functools import lru_cache
from pathlib import Path
import json

LEDGER = Path(__file__).resolve().parents[2] / 'data/reference/traditional_scoring_reconciliation.json'
KEYS = ('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id')
OUTCOME_COUNTS = ('pa','ab','h','single','double','triple','hr','bb','ibb','hbp','sf','sh','ci','so','tb','xbh')

def key(row):
    return tuple(row.get(k) for k in KEYS)

@lru_cache(maxsize=1)
def load_ledger():
    data=json.loads(LEDGER.read_text(encoding='utf-8'))
    if data['version']!=1:raise ValueError('Unsupported scoring ledger')
    entries=data['row_corrections']+data['strikeout_transfers']
    if len({key(e) for e in entries})!=len(entries):raise ValueError('Duplicate scoring ledger keys')
    return data

@lru_cache(maxsize=2)
def row_index(season):
    return {key(e):e for e in load_ledger()['row_corrections'] if e['season']==season}

def verify_event(row, entry):
    if row is None or key(row)!=key(entry) or row.get('events')!=entry['old_event']:
        raise ValueError('Scoring ledger source row mismatch: '+str(key(entry)))

def correct_rows(rows, season):
    """Change derived event classifications only, retaining all measured fields."""
    index=row_index(season)
    out=[]
    for row in rows:
        e=index.get(key(row))
        if e is None:out.append(row);continue
        verify_event(row,e)
        out.append({**row,'events':e['new_event'],'_official_no_ab':e['no_ab'],
                    '_raw_events':row['events']})
    return out

def transfer_entries(season, player_id):
    return [e for e in load_ledger()['strikeout_transfers'] if e['season']==season
            and player_id in (e['batter_id'],e['credited_batter_id'])]

def official_credit_rows(rows, season, player_id, fetch_raw):
    """Official PA-only view; incoming K has no invented pitch or tracking data.
    Caller must provide a raw row lookup to verify each transfer.
    """
    entries=transfer_entries(season,player_id)
    if not entries:return rows
    out=list(rows)
    for e in entries:
        verify_event(fetch_raw(e),e)
        if player_id==e['batter_id']:
            matching=[i for i,row in enumerate(out) if key(row)==key(e)]
            if len(matching)!=1:raise ValueError('Missing/duplicate outgoing scoring row')
            del out[matching[0]]
        else:
            out.append({'events':e['old_event']})
    return out

def apply_full_season_credit(result, rows, season, player_id, fetch_raw):
    """Only official actual-outcome totals change. Physical split/expected data
    retain the actual terminal batter; no fabricated pitch enters those samples.
    """
    entries=transfer_entries(season,player_id)
    if not entries:return result
    from app.services.hitter_stats import compute
    raw_pa=result['counts']['pa']
    official=compute(official_credit_rows(rows,season,player_id,fetch_raw),season=season)
    for name in OUTCOME_COUNTS:result['counts'][name]=official['counts'][name]
    result['traditional']=official['traditional']
    result['power']=official['power']
    result['denominators']['woba_denominator']=official['denominators']['woba_denominator']
    if 'event_counts' in result:result['event_counts']=official['event_counts']
    note=('Official full-season batting credit includes two-strike substitutions. '
          'Pitch groups and all filtered statistics retain the actual terminal batter; '
          'therefore PA totals across splits may differ from official season PA.')
    for m in result['traditional'].values():
        m['note']=(m.get('note','')+' '+note).strip()
    result['official_batting_credit']={'status':'reconciled_two_strike_substitution',
        'physical_terminal_pa':raw_pa,'official_pa':result['counts']['pa'],
        'pa_delta':result['counts']['pa']-raw_pa,'note':note}
    return result

"""Read-only validation of a locally reconciled MLB Hitter Dashboard database.

Run from the hitter app root after importing the two reference-only partial
backfill files. This does not alter tables or claim official/source completeness.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for buf in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(buf)
    return digest.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle',type=Path,default=Path('certification'),help='Folder holding validation_manifest.json and backfills')
    parser.add_argument('--output',type=Path,default=Path('statcast_reconciled_db_audit.json'))
    args=parser.parse_args()
    path=args.bundle
    contract=json.loads((path/'validation_manifest.json').read_text(encoding='utf-8'))
    backfills=json.loads((path/'partial_backfill_manifest.json').read_text(encoding='utf-8'))
    if contract['contract_version']!='statcast_event_ledger_keyset_v1':
        raise ValueError('Unsupported audit contract')

    from app import create_app
    from app.extensions import db
    from app.models import Game, Pitch, IngestionRun
    from sqlalchemy import select, func

    results={'contract_version':contract['contract_version'],
             'interpretation':'Identity parity against supplied earlier research Parquet only. Not independent certification of every recorded MLB event or full Statcast tracking.',
             'seasons':{}, 'all_reference_keysets_match':False}
    app=create_app()
    with app.app_context():
        all_ok=True
        for yr in (2025,2026):
            expected=contract['seasons'][str(yr)]
            archived=backfills['extracts'][str(yr)]
            src=path/archived['file']
            file_ok=src.is_file() and digest_file(src)==archived['sha256']
            imported=bool(db.session.scalar(select(IngestionRun.id).where(
                IngestionRun.source_sha256==archived['sha256'],IngestionRun.status=='succeeded')))
            key_sha=hashlib.sha256();count=0
            stmt=(select(Pitch.pitch_id).join(Game,Game.game_pk==Pitch.game_pk)
                .where(Game.season==yr).order_by(Pitch.pitch_id).execution_options(yield_per=20000))
            for key in db.session.scalars(stmt):
                key_sha.update((key+'\n').encode('utf-8'));count+=1
            games=int(db.session.scalar(select(func.count()).select_from(Game).where(Game.season==yr)) or 0)
            counts=db.session.execute(select(
                func.count(Pitch.launch_speed),func.count(Pitch.launch_angle),
                func.count(Pitch.hc_x),func.count(Pitch.hc_y),
                func.count(Pitch.bat_speed),func.count(Pitch.estimated_woba_using_speedangle),
            ).join(Game,Game.game_pk==Pitch.game_pk).where(Game.season==yr)).one()
            fields=dict(zip(['launch_speed','launch_angle','hc_x','hc_y','bat_speed','estimated_woba_using_speedangle'],map(int,counts)))
            checks={
                'backfill_file_sha256_matches_manifest':file_ok,
                'backfill_import_recorded_succeeded':imported,
                'pitch_event_count_matches_reference':count==expected['expected_event_rows'],
                'pitch_id_fingerprint_matches_reference':key_sha.hexdigest()==expected['keyset_sha256'],
                'game_count_matches_reference':games==expected['expected_games'],
                'tracked_field_non_null_counts_unchanged':fields==expected['expected_tracked_field_non_null'],
            }
            ok=all(checks.values());all_ok &=ok
            results['seasons'][str(yr)]={
                'checks':checks,'reference_key_parity_pass':ok,
                'observed_event_rows':count,'reference_event_rows':expected['expected_event_rows'],
                'observed_games':games,'reference_games':expected['expected_games'],
                'observed_pitch_id_keyset_sha256':key_sha.hexdigest(),
                'reference_pitch_id_keyset_sha256':expected['keyset_sha256'],
                'observed_tracked_field_non_null':fields,
            }
        results['all_reference_keysets_match']=all_ok
    args.output.write_text(json.dumps(results,indent=2),encoding='utf8')
    print(json.dumps(results,indent=2))
    print('FINAL STATUS: '+('REFERENCE KEYSET PARITY PASS' if all_ok else 'REFERENCE KEYSET PARITY FAIL'))
    if not all_ok:raise SystemExit(1)

if __name__=='__main__':main()

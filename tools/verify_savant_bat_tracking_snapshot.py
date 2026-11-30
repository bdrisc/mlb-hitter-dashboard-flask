"""Verify shipped snapshot against the exact regular-season CSVs saved by the audit."""
import argparse
import hashlib
import json
from pathlib import Path
from app.services.savant_bat_tracking import load_snapshot
from tools.audit_savant_bat_tracking import parse

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv-dir',type=Path,default=Path('data/cache/savant_bat_tracking_regular'))
    args=parser.parse_args();snapshot=load_snapshot()
    if not snapshot:raise SystemExit('Snapshot missing')
    counts={}
    for year in (2025,2026):
        source=snapshot['seasons'][str(year)]
        raw=(args.csv_dir/f'savant_bat_tracking_{year}.csv').read_bytes()
        if hashlib.sha256(raw).hexdigest()!=source['sha256']:raise SystemExit(f'{year}: source hash mismatch')
        records,_=parse(raw,year,'fraction')
        if {str(k):v for k,v in records.items()}!=source['players']:raise SystemExit(f'{year}: source value mismatch')
        counts[str(year)]=len(records)
    print(json.dumps({'status':'SAVANT_BAT_TRACKING_SNAPSHOT_PASS','matched':counts,'metrics_per_player':4},indent=2))
if __name__=='__main__':main()

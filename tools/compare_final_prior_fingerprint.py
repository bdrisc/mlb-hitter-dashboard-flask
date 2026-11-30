"""Compare frozen pre-statistical-audit baseline to a newly captured fingerprint."""
import argparse,json
from pathlib import Path
from tools.phase8_fingerprint import compare_prior

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--prior',type=Path,required=True);p.add_argument('--current',type=Path,required=True)
    p.add_argument('--output',type=Path,default=Path('final_prior_fingerprint_comparison.json'))
    a=p.parse_args();r=compare_prior(json.loads(a.prior.read_text(encoding='utf8')),json.loads(a.current.read_text(encoding='utf8')))
    a.output.write_text(json.dumps(r,indent=2)+'\n',encoding='utf8');print(json.dumps(r,indent=2));return int(bool(r['differences']))
if __name__=='__main__':raise SystemExit(main())

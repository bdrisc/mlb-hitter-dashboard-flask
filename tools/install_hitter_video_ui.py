"""Install only the Phase 3 integration hooks into the full local source."""
from pathlib import Path
import argparse
import json
import shutil

EDITS = json.loads(r'''[
  [
    "app/templates/hitter_dashboard.html",
    "{% block head %}",
    "{% block head %}<link rel=\"stylesheet\" href=\"{{ url_for('static',filename='hitter-video.css') }}\">"
  ],
  [
    "app/templates/hitter_dashboard.html",
    "    <section class=\"dashboard-section\" id=\"contact-space-section\"",
    "    {% include \"hitter_video.html\" %}\n    <section class=\"dashboard-section\" id=\"contact-space-section\""
  ],
  [
    "app/templates/hitter_dashboard.html",
    "{% block scripts %}",
    "{% block scripts %}<script src=\"{{ url_for('static',filename='hitter-video.js') }}\" defer></script>"
  ],
  [
    "app/static/hitter_phase3.js",
    "    const thisRequest=++requestId;",
    "    const thisRequest=++requestId;\n    const appliedId=selectedId, appliedParams=filterParams();\n    window.HitterVideo?.clear();"
  ],
  [
    "app/static/hitter_phase3.js",
    "api(`hitters/${selectedId}/analysis?`+filterParams().toString(),controller.signal)",
    "api(`hitters/${appliedId}/analysis?`+appliedParams.toString(),controller.signal)"
  ],
  [
    "app/static/hitter_phase3.js",
    "      if(thisRequest!==requestId)return;",
    "      if(thisRequest!==requestId || appliedId!==selectedId)return;"
  ],
  [
    "app/static/hitter_phase3.js",
    "      $('empty').hidden=true;$('profile').hidden=false;",
    "      $('empty').hidden=true;$('profile').hidden=false;\n      window.HitterVideo?.setScope(appliedId,appliedParams);"
  ],
  [
    "app/static/hitter_phase3.js",
    "api(`hitters/${selectedId}/visuals?`+filterParams().toString(),controller.signal)",
    "api(`hitters/${appliedId}/visuals?`+appliedParams.toString(),controller.signal)"
  ],
  [
    "app/static/hitter_phase3.js",
    "        ++requestId;if(controller)controller.abort();$('profile').hidden=true;",
    "        ++requestId;if(controller)controller.abort();window.HitterVideo?.clear();$('profile').hidden=true;"
  ],
  [
    "app/static/hitter_phase3.js",
    "      $('hitter').addEventListener('change',()=>{\n",
    "      $('hitter').addEventListener('change',()=>{\n        ++requestId;if(controller)controller.abort();window.HitterVideo?.clear();\n        $('loading').hidden=true;$('apply-filters').disabled=false;\n"
  ],
  [
    "app/static/hitter_phase3.js",
    "    else {selectedId=null;sel.value='';}",
    "    else {if(selectedId){++requestId;if(controller)controller.abort();window.HitterVideo?.clear();$('profile').hidden=true;$('empty').hidden=false;$('loading').hidden=true;$('apply-filters').disabled=false;}selectedId=null;sel.value='';}"
  ]
]''')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    pending={}
    for rel, old, new in EDITS:
        path=root/rel
        if path not in pending:
            pending[path]=path.read_text(encoding="utf-8-sig")
        source=pending[path]
        if source.count(new)==1:
            continue
        if source.count(old)!=1 or new in source:
            raise SystemExit("Integration marker changed; no files modified: "+rel+" / "+old[:70])
        pending[path]=source.replace(old,new,1)
    for path, source in pending.items():
        if source==path.read_text(encoding="utf-8-sig"):
            print("Already installed:",path.relative_to(root))
            continue
        if not args.check:
            backup=root/"outputs"/"video_phase3_backup"/path.relative_to(root)
            backup.parent.mkdir(parents=True,exist_ok=True)
            if not backup.exists():
                shutil.copy2(path,backup)
            path.write_text(source,encoding="utf-8")
        print("Ready:" if args.check else "Patched:",path.relative_to(root))


if __name__=="__main__":
    main()

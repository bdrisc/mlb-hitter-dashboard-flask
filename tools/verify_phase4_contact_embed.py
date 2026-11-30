"""Read-only smoke audit for the embedded Contact Space Flask integration.

No database queries, migrations, or changes. Uses Flask's test client to
validate the route response and unchanged frozen Explorer asset manifest.
"""
from __future__ import annotations

import json
from pathlib import Path

from app import create_app
from tools.install_phase4_explorer import validate


def run() -> dict:
    app = create_app({"TESTING": True})
    with app.test_client() as client:
        dashboard = client.get('/hitter-dashboard')
        compact = client.get('/contact-explorer/?compact=1&mlbam_id=592450&year=2025')
        full = client.get('/contact-explorer/?mlbam_id=592450&year=2025')
        static_files = [
            'hitter_contact_embed.js','contact_explorer_embed.css','contact_explorer_embed.js',
            'contact_explorer_bridge.js',
        ]
        ok = [dashboard.status_code == 200,
              compact.status_code == 200,full.status_code == 200,
              dashboard.headers.get('X-Frame-Options') == 'DENY',
              compact.headers.get('X-Frame-Options') == 'SAMEORIGIN',
              compact.headers.get('Content-Security-Policy') == "frame-ancestors 'self'",
              full.headers.get('X-Frame-Options') == 'SAMEORIGIN',
              b'id="contact-space-frame"' in dashboard.data,
              b'hitter_contact_embed.js' in dashboard.data,
              b'contact_explorer_embed.css' in compact.data,
              b'contact_explorer_embed.js' in compact.data,
              b'contact-embed' not in full.data,
              b'assets/explorer.js' in compact.data,
              b'assets/explorer.js' in full.data,
              ]
        for name in static_files:
            ok.append(client.get('/static/'+name).status_code == 200)
        for path in ('assets/explorer.js','data/grid.json','data/players.json','data/summary.json'):
            ok.append(client.head('/contact-explorer/'+path).status_code == 200)
        if not all(ok):
            raise RuntimeError('Embedded Contact Space integration smoke test failed: '+str([i for i,passed in enumerate(ok) if not passed]))

    folder = Path(app.root_path) / 'contact_explorer'
    recorded = json.loads((folder/'PHASE4_FROZEN_SOURCE.json').read_text(encoding='utf-8'))
    current = validate(folder)
    if current['files'] != recorded['files'] or current['frozen_commit'] != recorded['frozen_commit']:
        raise RuntimeError('Frozen Explorer assets no longer match the installed manifest')
    return {"status": "EMBEDDED_CONTACT_SPACE_INTEGRATION_PASS",
            "route_checks":len(ok),
            "frozen_assets_unchanged":True,
            "frozen_revision":current['frozen_commit'],
            "overlay_counts":current['published_overlay_counts'],
            "model_files":len(current['files'])}


def main():
    print(json.dumps(run(),indent=2))


if __name__ == '__main__':
    main()

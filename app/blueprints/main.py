"""Browser routes consistent with the pitcher's dashboard."""
from __future__ import annotations

from flask import Blueprint, redirect, render_template, url_for

main = Blueprint("main", __name__)


@main.get("/")
def index():
    return render_template("index.html")


@main.get("/hitter-dashboard")
@main.get("/savant-card")
def hitter_dashboard():
    return render_template("hitter_dashboard.html")

# Frozen upstream Batted-Ball Explorer: original JS and model assets remain unchanged.
# Compact HTML presentation is applied on demand for an in-dashboard iframe.
def prepare_contact_space_html(source: str, *, bridge_url: str, compact: bool,
                               embed_css_url: str = '', embed_js_url: str = '') -> str:
    if '</body>' not in source:
        raise ValueError('Explorer source format changed: missing closing body tag')
    if compact:
        if '</head>' not in source or not embed_css_url or not embed_js_url:
            raise ValueError('Explorer compact HTML contract is missing')
        # The class and light theme apply only to the iframe. All underlying
        # frozen probability grids, points and renderers are left alone.
        addon = ('<script>document.documentElement.classList.add("contact-embed");'
                 'document.documentElement.dataset.theme="light";'
                 'document.documentElement.style.colorScheme="light";</script>'
                 '<link rel="stylesheet" href="' + embed_css_url + '">')
        source = source.replace('</head>', addon + '</head>', 1)
        source = source.replace('assets/explorer.js?', 'assets/explorer.js?compact=1&', 1)
    scripts = '<script src="' + bridge_url + '" defer></script>'
    if compact:
        scripts += '<script src="' + embed_js_url + '" defer></script>'
    return source.replace('</body>', scripts + '</body>', 1)


@main.get('/contact-explorer/')
def contact_explorer():
    from flask import Response, current_app, request, url_for
    from pathlib import Path
    folder=Path(current_app.root_path)/'contact_explorer'
    page=folder/'index.html'
    if not page.is_file():
        return Response('Contact Space assets have not been installed. '
                        'Run: python -m tools.install_phase4_explorer',
                        status=503,content_type='text/plain; charset=utf-8')
    compact = request.args.get('compact') == '1'
    try:
        source = prepare_contact_space_html(
            page.read_text(encoding='utf-8'),
            bridge_url=url_for('static',filename='contact_explorer_bridge.js'),
            compact=compact,
            embed_css_url=url_for('static',filename='contact_explorer_embed.css') if compact else '',
            embed_js_url=url_for('static',filename='contact_explorer_embed.js') if compact else '',
        )
    except ValueError:
        return Response('Explorer source format changed; integration paused.',status=503)
    return Response(source,content_type='text/html; charset=utf-8')

@main.get('/contact-explorer/assets/<path:asset>')
@main.get('/contact-explorer/data/<path:asset>')
def contact_explorer_asset(asset):
    from flask import current_app, send_from_directory, request
    from pathlib import Path
    # Flask send_from_directory applies Werkzeug safe_join traversal protection.
    segment='assets' if request.path.startswith('/contact-explorer/assets/') else 'data'
    folder=Path(current_app.root_path)/'contact_explorer'/segment
    if segment=='assets' and asset=='explorer.js' and request.args.get('compact')=='1':
        from flask import Response
        source=(folder/asset).read_text(encoding='utf-8')
        try: source=compact_explorer_profile(source)
        except ValueError:return Response('Explorer profile contract changed',status=503,content_type='text/plain')
        return Response(source,content_type='application/javascript; charset=utf-8')
    return send_from_directory(folder,asset,conditional=True)


def compact_explorer_profile(source):
    # Compact profile display only; keep frozen grids, samples, scenario math and upstream files.
    edits=(('b[1]>=10&&b[1]<=50','b[1]>=20&&b[1]<=40',2),
           ('Hard Contact at 10–50° LA','Hard Contact at 20–40° LA',1),
           ('10–50° Air Contact Pulled','20–40° Air Contact Pulled',1),
           ("[`${p.ev.toFixed(1)} mph`,'Average Exit Velocity'],",'',1))
    for old,new,count in edits:
        if source.count(old)!=count:raise ValueError('Explorer profile contract changed: '+old)
        source=source.replace(old,new)
    return source

# Phase 6 — separate frozen 2027 forecasting application. No query of local
# 2025–2026 pitch filters or destructive modifications to the upstream engine.
PROJECTION_LAB_ASSETS = frozenset({
    'app.js', 'engine.js', 'style.css', 'plate.svg',
    'hitter_what_if_app_data.json', 'player-bios.json',
})


def prepare_projection_lab_html(source: str, *, bridge_url: str, dashboard_url: str,
                                skin_url: str, compact: bool = False) -> str:
    """Add navigation/MLBAM deep linking without editing a byte of the vendor JS."""
    marker = '<header class="page-head">'
    if marker not in source or '</body>' not in source or '</head>' not in source:
        raise ValueError('Pinned projection frontend HTML contract changed.')
    nav = ('<nav class="phase6-return" aria-label="Dashboard return">'
           '<a href="' + dashboard_url + '">← Back to Hitter Dashboard</a>'
           '<span>Separate 2027 forecast · not current-season statistics</span></nav>'
           '<div id="phase6-deeplink-status" class="phase6-deeplink-status" role="status"></div>')
    if compact:
        source = source.replace('<html lang="en">', '<html lang="en" class="projection-compact">', 1)
    source = source.replace(marker, nav + marker, 1)
    source = source.replace('</head>', '<link rel="stylesheet" href="' + skin_url + '"></head>', 1)
    source = source.replace('</body>', '<script src="' + bridge_url + '" defer></script></body>', 1)
    return source


@main.get('/projection-lab/')
def projection_lab():
    from pathlib import Path
    from flask import Response, current_app, request, url_for
    source = Path(current_app.root_path) / 'projection_lab' / 'index.html'
    if not source.is_file():
        return Response('The pinned 2027 wOBA Projection Lab is not installed. '
                        'Run: python -m tools.install_phase6_projection',
                        status=503, content_type='text/plain; charset=utf-8')
    try:
        html = prepare_projection_lab_html(
            source.read_text(encoding='utf-8'),
            bridge_url=url_for('static', filename='projection_lab_bridge.js'),
            dashboard_url=url_for('main.hitter_dashboard'),
            skin_url=url_for('static', filename='projection_lab_shell.css'),
            compact=request.args.get('compact')=='1',
        )
    except ValueError:
        return Response('Pinned projection frontend changed; integration paused.', status=503)
    return Response(html, content_type='text/html; charset=utf-8')


@main.get('/projection-lab/cohort.json')
def projection_lab_cohort():
    from pathlib import Path
    from flask import Response, current_app, send_from_directory
    directory = Path(current_app.root_path) / 'projection_lab'
    if not (directory / 'cohort.json').is_file():
        return Response('Pinned projection cohort unavailable.', status=503,
                        content_type='text/plain; charset=utf-8')
    return send_from_directory(directory, 'cohort.json', conditional=True, mimetype='application/json')


@main.get('/projection-lab/<path:asset>')
def projection_lab_asset(asset):
    from pathlib import Path
    from flask import abort, current_app, send_from_directory
    if asset not in PROJECTION_LAB_ASSETS:
        abort(404)
    directory = Path(current_app.root_path) / 'projection_lab'
    return send_from_directory(directory, asset, conditional=True)

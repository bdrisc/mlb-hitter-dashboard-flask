"""Embedded full-season Contact Space presentation, isolation and iframe security."""
from __future__ import annotations

from app.blueprints.main import prepare_contact_space_html


def test_full_view_keeps_original_markup():
    original = '<html><head><title>Explorer</title></head><body><main>3D</main></body></html>'
    output = prepare_contact_space_html(original, bridge_url='/static/contact_explorer_bridge.js', compact=False)
    assert output.startswith('<html><head><title>Explorer</title></head>')
    assert 'contact-embed' not in output
    assert 'contact_explorer_embed.css' not in output
    assert '/static/contact_explorer_bridge.js' in output


def test_embedded_view_injects_compact_presentation_not_model_code():
    original = '<html><head><title>Explorer</title></head><body><main>3D</main><script type="module" src="assets/explorer.js?v=theme1"></script></body></html>'
    output = prepare_contact_space_html(
        original, bridge_url='/static/contact_explorer_bridge.js',compact=True,
        embed_css_url='/static/contact_explorer_embed.css',embed_js_url='/static/contact_explorer_embed.js')
    assert output.count('contact_explorer_embed.css') == 1
    assert output.count('contact_explorer_embed.js') == 1
    assert output.count('contact_explorer_bridge.js') == 1
    assert 'classList.add("contact-embed")' in output
    assert '<main>3D</main>' in output
    assert 'assets/explorer.js?compact=1&v=theme1' in output
    standalone = prepare_contact_space_html(original,bridge_url='/bridge',compact=False)
    assert 'assets/explorer.js?v=theme1' in standalone and 'compact=1' not in standalone
    assert 'document.documentElement.dataset.theme="light"' in output


def test_embedded_view_rejects_unexpected_upstream_markup():
    import pytest
    with pytest.raises(ValueError, match='closing body'):
        prepare_contact_space_html('<head></head>',bridge_url='/bridge',compact=True,
                                   embed_css_url='/css',embed_js_url='/js')
    with pytest.raises(ValueError, match='compact HTML'):
        prepare_contact_space_html('<body></body>',bridge_url='/bridge',compact=True,
                                   embed_css_url='/css',embed_js_url='/js')


def test_dashboard_has_embedded_view_and_full_link(client):
    response=client.get('/hitter-dashboard')
    assert response.status_code==200
    html=response.get_data(as_text=True)
    assert 'id="contact-space-frame"' in html
    assert 'id="contact-space-link"' in html
    assert 'hitter_contact_embed.js' in html
    # The presentation uses unhyphenated labels; retain the scope contract.
    assert 'Full season 2025/2026 overlay only' in html
    assert 'does not inherit zone, count, pitch family, velocity, date, or handedness filters' in html
    assert response.headers.get('X-Frame-Options')=='DENY'


def test_only_explorer_is_embeddable_same_origin(client):
    response=client.get('/contact-explorer/?compact=1&mlbam_id=592450&year=2025')
    # If frozen assets are unavailable in isolated CI, it returns 503; the
    # per-route embedding policy must still be applied to that response.
    assert response.status_code in (200,503)
    assert response.headers.get('X-Frame-Options')=='SAMEORIGIN'
    assert response.headers.get('Content-Security-Policy')=="frame-ancestors 'self'"
    assert client.get('/').headers['X-Frame-Options']=='DENY'


def test_dashboard_presentation_cleanup(client):
    response=client.get('/hitter-dashboard')
    assert response.status_code==200
    html=response.get_data(as_text=True)
    assert '<h2 id="contact-space-heading">3D Batted Ball Explorer</h2>' in html
    for label in ('Chart Data &amp; Definitions','Tracking Details','Contact Space Methodology'):
        assert '<summary>'+label+'</summary>' not in html
    assert 'id="contact-space-frame"' in html
    assert 'id="platoon-rows"' in html
    assert 'Full season 2025/2026 overlay only' in html


def test_compact_profile_omits_average_ev_only():
    from pathlib import Path
    from app.blueprints.main import compact_explorer_profile
    source = (Path(__file__).resolve().parents[1] / 'app' / 'contact_explorer' / 'assets' / 'explorer.js').read_text(encoding='utf-8')
    compact = compact_explorer_profile(source)
    ev_card = "[`${p.ev.toFixed(1)} mph`,'Average Exit Velocity'],"
    assert source.count(ev_card) == 1 and ev_card not in compact
    assert compact.count('b[1]>=20&&b[1]<=40') == 2
    assert compact == (source.replace('b[1]>=10&&b[1]<=50','b[1]>=20&&b[1]<=40')
                       .replace('Hard Contact at 10–50° LA','Hard Contact at 20–40° LA')
                       .replace('10–50° Air Contact Pulled','20–40° Air Contact Pulled')
                       .replace(ev_card,''))
    for label in ('Observed Fixed-Weight wOBAcon','Modeled wOBAcon','Hard Contact at 20–40° LA','20–40° Air Contact Pulled'):
        assert label in compact

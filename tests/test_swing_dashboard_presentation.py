from pathlib import Path


def test_consolidated_tracking_with_swing_scores_without_separate_section():
    root = Path(__file__).resolve().parents[1]
    html = (root / 'app/templates/hitter_dashboard.html').read_text(encoding='utf-8')
    script = (root / 'app/static/hitter_phase5.js').read_text(encoding='utf-8')
    overview = html.split('id="overview-section"', 1)[1].split('</section>', 1)[0]
    assert 'id="bat-stats"' in overview
    assert html.count('id="bat-stats"') == 1
    for identifier in ('swing-mechanics-section', 'swing-measurement-cards', 'swing-side-rows',
                       'swing-model-side', 'swing-score-cards', 'swing-change-feature', 'swing-run-scenario'):
        assert f'id="{identifier}"' not in html
        assert identifier not in script
    assert 'Model Supported Swing Profiles' not in html
    assert '/swing-sensitivity' not in script
    assert 'swing-mechanics?' in script
    for key in ('attack_angle', 'tilt', 'attack_direction', 'contact_x', 'contact_y'):
        assert key in script
    assert 'published_full_season' in script and 'published_advanced_swing' in script
    assert 'published_swing_plus' in script and 'oof_plus' in script
    assert 'season_side_descriptive' in script
    assert 'cSwing+' in script and 'dSwing+' in script
    assert 'id="contact-space-frame"' in html
    assert 'id="projection-lab-frame"' in html

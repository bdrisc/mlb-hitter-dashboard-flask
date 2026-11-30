"""Hosted browser QA for the sealed 2026 public hitter cohort."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from urllib.parse import urlparse, parse_qs


EXPECTED_CHECKS = (
    'Harper 2026 / responsive navigation',
    'charts and heatmap modes',
    'pitch grouping and keyboard focus',
    'Platoon row filter and toggle','Zone and count multi-select',
    'Consolidated Bat Tracking',
    'embedded Contact Space',
    'player switch and public season restriction',
    'Projection Lab deep link and scenario modes',
)


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def run(url, channel, out):
    from playwright.sync_api import sync_playwright, expect
    expect.set_options(timeout=20000)
    u = urlparse(url)
    require(u.scheme == 'https' and u.hostname == 'mlb-hitter-dashboard-flask.onrender.com', 'Verified hosted target only')
    out.mkdir(parents=True, exist_ok=True)
    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel or None, headless=True)
        for width, height in ((1440,900), (1024,768), (390,844)):
            context = browser.new_context(viewport={'width':width,'height':height}, device_scale_factor=1)
            context.set_default_timeout(60000)
            context.set_default_navigation_timeout(120000)
            page = context.new_page()
            errors, http_errors, checks = [], [], []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.on('response', lambda r: http_errors.append({'path':urlparse(r.url).path,'status':r.status}) if r.status >= 400 and urlparse(r.url).hostname == u.hostname else None)
            result = {'viewport':[width,height], 'checks':checks}
            stage = 'initialize'
            def mark(name):
                checks.append(name)
            def shot(locator, name):
                locator.screenshot(path=str(out/f'{name}_{width}.png'), timeout=30000)
            def analysis(action, player_id, season):
                with page.expect_response(lambda r: f'/hitters/{player_id}/analysis?' in r.url and parse_qs(urlparse(r.url).query).get('season') == [str(season)] and r.status==200) as response:
                    action()
                data = response.value.json()
                expect(page.locator('#profile')).to_be_visible()
                expect(page.locator('#loading')).to_be_hidden()
                require(data['player']['mlbam_id']==player_id, 'Wrong analysis player')
                expect(page.locator('#player-season')).to_have_text(str(season))
                return data
            def choose(player_id, season):
                page.locator('#search').fill(str(player_id))
                page.wait_for_function('id => Array.from(document.querySelector("#hitter").options).some(o=>o.value===id)', arg=str(player_id))
                page.locator('#hitter').select_option(str(player_id))
                return analysis(lambda:page.locator('#apply-filters').click(),player_id,season)
            def verify_tracking(data, hand):
                grid=page.locator('#bat-stats')
                page.wait_for_function("([id,hand])=>{const g=document.querySelector('#bat-stats');return g.dataset.trackingPlayer===String(id)&& (new URLSearchParams(g.dataset.trackingQuery).get('pitcher_hand')||'')===hand && g.dataset.trackingStatus==='ready'}",arg=[data['player']['mlbam_id'],hand])
                expect(grid).to_have_attribute('data-tracking-status','ready',timeout=30000)
                expect(grid).to_have_attribute('data-tracking-player',str(data['player']['mlbam_id']))
                require(parse_qs(grid.get_attribute('data-tracking-query')).get('pitcher_hand',[''])[0]==hand,'Tracking filter mismatch')
                expect(grid.locator('.stat')).to_have_count(10)
                expect(grid.locator('[data-swing-plus]')).to_have_count(2)
                expect(grid.locator('[data-advanced-metric]')).to_have_count(5)
                labels=grid.locator('.stat small').all_text_contents()
                require(labels==['Avg Bat Speed','Fast Swing%','Swing Length','Attack Angle','Swing Path Tilt','Attack Direction','Contact Position X','Contact Position Y','cSwing+','dSwing+'],'Tracking metric labels or ordering mismatch')
                payload=page.request.get(url.rstrip('/')+f"/api/v1/hitters/{data['player']['mlbam_id']}/swing-mechanics?"+grid.get_attribute('data-tracking-query')).json()
                official=payload['published_advanced_swing']; local=payload['bat_tracking']['overall']['metrics']
                if hand: require(official['status']!='published_full_season','Filtered published advanced statistics leak')
                for key in ('attack_angle','tilt','attack_direction','contact_x','contact_y'):
                    m=official.get('metrics',{}).get(key,{}) if official['status']=='published_full_season' else {}
                    value=m.get('value') if m.get('value') is not None else local[key]['value']
                    shown=grid.locator(f'[data-advanced-metric="{key}"] strong').inner_text()
                    if value is None: require(shown=='—','Unexpected measured value: '+key)
                    else: require(abs(float(shown.replace('°','').replace(' in',''))-value)<=0.050001,'Displayed advanced metric mismatch: '+key)
                model=payload['published_swing_plus']
                if hand: require(model['status']=='not_applicable_filtered_scope','Filtered Swing+ leak')
                profiles=model['profiles'] if model['status']=='season_side_descriptive' else []
                for target in ('contact_rate','xwobacon'):
                    card=grid.locator(f'[data-swing-plus="{target}"]')
                    expect(card.locator('.swing-plus-value')).to_have_count(len(profiles) or 1)
                    if not profiles:
                        expect(card.locator('strong')).to_have_text('—')
                    for profile in profiles:
                        value=profile['scores'].get(target,{}).get('oof_plus')
                        actual=card.locator(f'[data-side="{profile["side"]}"] strong').inner_text()
                        if value is None: require(actual=='—','Unexpected Swing+ score')
                        else: require(abs(float(actual)-value)<=0.500001 and actual==str(int(float(actual))),'Displayed OOF Swing+ mismatch')
            def projection_ready(player_id, name):
                # The iframe is lazy-loaded. Its previous document can remain
                # visible until navigation commits, even after its src changes.
                selector='#projection-lab-frame'
                page.locator(selector).scroll_into_view_if_needed()
                page.wait_for_function("""([selector,id,name])=>{
                    try {
                        const f=document.querySelector(selector),d=f.contentDocument;
                        if(f.hidden||!d||d.readyState!=='complete')return false;
                        const u=new URL(f.contentWindow.location.href);
                        const w=d.querySelector('#workbench'),p=d.querySelector('#player');
                        const title=d.querySelector('#out-head'),baseline=d.querySelector('#baseline');
                        const status=d.querySelector('#phase6-deeplink-status');
                        return u.pathname==='/projection-lab/'&&u.searchParams.get('compact')==='1'&&
                          u.searchParams.get('mlbam_id')===id&&w&&!w.hidden&&p?.value===id&&
                          title?.textContent.trim()===name&&status?.textContent.includes('2027 Forecast')&&
                          !!baseline?.textContent.trim()&&baseline.textContent.trim()!=='—';
                    } catch (_) { return false; }
                }""",arg=[selector,str(player_id),name],timeout=60000)
                return page.frame_locator(selector)
            def visual_ready():
                expect(page.locator('#visual-state')).to_contain_text('selected pitch rows')
                require(not page.locator('#error').is_visible(), 'Dashboard error')
            def overflow():
                return page.evaluate('Math.max(0,document.documentElement.scrollWidth-innerWidth)')
            try:
                page.goto(url.rstrip('/')+'/hitter-dashboard',wait_until='domcontentloaded')
                page.wait_for_function("Array.from(document.querySelector('#season').options).some(x=>x.value==='2026')")
                if page.locator('#season').input_value()!='2026': page.locator('#season').select_option('2026')
                stage='Harper 2026 / responsive navigation'
                base=choose(547180,2026); visual_ready()
                for selector in ('.brand-mark','#monogram','#pitch-count','#pa-count','#handedness-rows'):
                    require(page.locator(selector).count()==0,'Removed element remains: '+selector)
                expect(page.locator('#sample-summary')).to_be_hidden()
                require(page.locator('#platoon-section th').all_text_contents()==['Opponent','PA','AVG','SLG','xwOBA','Swing%','Chase%','Whiff%','HH%','Barrel%','Avg EV'],'Platoon columns mismatch')
                require(all(n==11 for n in page.locator('#platoon-rows tr').evaluate_all('(rows)=>rows.map(r=>r.cells.length)')),'Platoon row alignment')
                if width<=600:
                    require(page.locator('.site-header').evaluate('(e)=>getComputedStyle(e).position') not in ('sticky','fixed'),'Mobile header still sticky')
                require(overflow()<=2,'Dashboard horizontal overflow')
                shot(page.locator('#discipline-stats'),'discipline');mark(stage)
                stage='charts and heatmap modes'
                for id_ in ('chart-spray','chart-evla','chart-location','chart-count'):
                    loc=page.locator('#'+id_);expect(loc).to_be_visible()
                    require(loc.evaluate('c=>c.width>0 && c.height>0 && c.getBoundingClientRect().width>0'),'Canvas has no area: '+id_)
                    shot(loc,id_)
                for mode, phrase in [('whiff','Red: lower whiff rate'),('swing','Red: higher swing rate'),('density','')]:
                    page.locator('#location-metric').select_option(mode)
                    if mode=='density': expect(page.locator('#location-comparison-legend')).to_be_hidden()
                    else:
                        expect(page.locator('#location-comparison-legend')).to_be_visible()
                        expect(page.locator('#location-comparison-legend')).to_contain_text(phrase)
                for id_ in ('chart-spray','chart-evla'):
                    require(page.locator('#'+id_).evaluate('c=>c.closest(".phase4-chart-panel").getBoundingClientRect().bottom-c.getBoundingClientRect().bottom<=12'),'Unnecessary chart bottom space: '+id_)
                if width>800:
                    require(page.evaluate("""()=>{const a=document.querySelector('#chart-spray').closest('.phase4-chart-panel').getBoundingClientRect(),b=document.querySelector('#chart-evla').closest('.phase4-chart-panel').getBoundingClientRect();return Math.abs(a.top-b.top)<=2&&Math.abs(a.bottom-b.bottom)<=2}"""),'Batted ball chart cards do not align')
                for label in ('Chart Data & Definitions','Tracking Details','Contact Space Methodology'):
                    require(page.locator('summary').filter(has_text=label).count()==0,'Removed details remain: '+label)
                visual=page.request.get(url.rstrip('/')+'/api/v1/hitters/547180/visuals?season=2026').json()
                cells=visual['location']['zone_grid']['cells']
                require(all(c['league_comparison']['swing_pct']['league_rate'] is not None for c in cells if c['pitches']),'Missing league swing reference')
                require(all(c['league_comparison']['whiff_pct']['league_rate'] is not None for c in cells if c['swings']),'Missing league whiff reference')
                mark(stage)
                stage='pitch grouping and keyboard focus'
                for mode in ('types','velocity','families'):
                    d=analysis(lambda:page.locator('#group-by').select_option(mode),547180,2026)
                    require(d['group_by']==mode,'Grouping mismatch')
                row=page.locator('#pitch-performance-rows tr[data-bucket]').first
                expect(row).to_be_visible();key=row.get_attribute('data-bucket')
                d=analysis(lambda:row.press('Enter'),547180,2026)
                require(d['selected_bucket']==key and d['selected_pitches']<=base['selected_pitches'],'Pitch group focus mismatch')
                require(d['phase7_scores']==base['phase7_scores'],'Season score changed with pitch group')
                d=analysis(lambda:page.locator('#reset-filters').click(),547180,2026)
                require(d['is_full_season'] and d['selected_pitches']==base['selected_pitches'],'Reset did not restore sample');mark(stage)
                stage='Platoon row filter and toggle'
                rhp=page.locator('#platoon-rows tr[data-pitcher-hand=R]')
                lhp=page.locator('#platoon-rows tr[data-pitcher-hand=L]')
                for hand,row,action in [('R',rhp,lambda:rhp.click()),('L',lhp,lambda:lhp.press('Enter'))]:
                    d=analysis(action,547180,2026)
                    require(d['filters']['pitcher_hand']==hand and d['selected_pitches']<base['selected_pitches'],'Platoon filter not applied')
                    expect(page.locator('#pitcher-hand')).to_have_value(hand)
                    expect(row).to_have_class('selected')
                    verify_tracking(d, hand)
                d=analysis(lambda:lhp.press('Space'),547180,2026)
                require(d['is_full_season'] and d['selected_pitches']==base['selected_pitches'],'Platoon toggle did not restore sample')
                mark(stage)
                stage='Zone and count multi-select'
                visual_ready()
                z1=page.locator('#zone-selectors button[data-zone="1"]')
                z5=page.locator('#zone-selectors button[data-zone="5"]')
                d=analysis(lambda:z1.click(),547180,2026)
                require(d['filters']['zones']=='1' and not d['is_full_season'],'Zone selection mismatch')
                loc=page.locator('#chart-location')
                dim=loc.evaluate('e=>({w:e.clientWidth,h:e.clientHeight})')
                d=analysis(lambda:loc.click(position={'x':dim['w']/2,'y':(dim['h']-15)/2}),547180,2026)
                require(d['filters']['zones']=='1,5','Zone multi-select mismatch')
                c0=page.locator('#count-samples button[data-count="0-0"]')
                c1=page.locator('#count-samples button[data-count="1-0"]')
                count_canvas=page.locator('#chart-count')
                dim=count_canvas.evaluate('e=>({w:e.clientWidth,h:e.clientHeight})')
                d=analysis(lambda:count_canvas.click(position={'x':45+(dim['w']-61)/24,'y':dim['h']/2}),547180,2026)
                d=analysis(lambda:c1.click(),547180,2026)
                require(d['filters']['count']=='0-0,1-0' and d['filters']['zones']=='1,5','Combined zone/count filters mismatch')
                verify_tracking(d,'')
                expect(page.locator('#bat-stats [data-swing-plus="contact_rate"] strong')).to_have_text('—')
                expect(page.locator('#bat-stats [data-swing-plus="xwobacon"] strong')).to_have_text('—')
                d=analysis(lambda:z1.click(),547180,2026)
                require(d['filters']['zones']=='5','Zone toggle mismatch')
                d=analysis(lambda:page.locator('#clear-counts').click(),547180,2026)
                require(d['filters']['count'] is None and d['filters']['zones']=='5','Clear counts mismatch')
                d=analysis(lambda:page.locator('#reset-filters').click(),547180,2026)
                require(d['is_full_season'] and d['selected_pitches']==base['selected_pitches'],'Reset zone/count mismatch')
                mark(stage)
                stage='Consolidated Bat Tracking' 
                verify_tracking(d, '')
                require(page.locator('#count-samples span').count()==12,'Missing count sample sizes')
                for selector in ('#swing-mechanics-section','#swing-model-side','#swing-score-cards','#swing-side-rows','#swing-change-feature','#swing-run-scenario'):
                    require(page.locator(selector).count()==0,'Removed swing section remains: '+selector)
                require(page.locator('#overview-section #bat-stats').count()==1,'Bat tracking is not in Performance Metrics')
                require(overflow()<=2,'Performance metrics horizontal overflow')
                shot(page.locator('#overview-section'),'performance_metrics');mark(stage)
                stage='embedded Contact Space'
                iframe=page.locator('#contact-space-frame');iframe.scroll_into_view_if_needed()
                frame=page.frame_locator('#contact-space-frame')
                expect(frame.locator('#profileTitle')).to_have_text('Bryce Harper')
                expect(frame.locator('#space')).to_have_attribute('data-compact-default-zoom','1.1')
                require(frame.locator('html').evaluate("e=>getComputedStyle(e).getPropertyValue('--mint').trim()")=='#0b6877','Embedded theme mismatch')
                expect(frame.locator('#profileCount')).to_contain_text('2026')
                expect(frame.locator('#playerStats')).to_contain_text('20–40°')
                require('10–50°' not in frame.locator('#playerStats').inner_text(),'Old launch angle profile labels')
                expect(frame.locator('#playerStats > .stat')).to_have_count(4)
                require('Average Exit Velocity' not in frame.locator('#playerStats').inner_text(),'Redundant average EV card remains')
                expect(page.locator('#contact-space-heading')).to_have_text('3D Batted Ball Explorer')
                expect(page.locator('#contact-embed-selected')).to_contain_text('batted balls')
                expect(frame.locator('#overlayContext')).to_be_hidden()
                expect(frame.locator('.space-panel h2')).to_have_text('3D Batted Ball Map')
                expect(frame.locator('#minSupport option').first).to_have_text('30 batted balls')
                expect(frame.locator('#profileDescription')).to_contain_text('training batted balls')
                frame.locator('#metric').select_option('woba')
                expect(frame.locator('#legendMetric')).to_contain_text('wOBAcon')
                frame.locator('[data-view="side"]').click()
                expect(frame.locator('[data-view="side"]')).to_have_class('active')
                frame.locator('#resetView').click()
                expect(frame.locator('[data-view="catcher"]')).to_have_class('active')
                frame.locator('#ev').evaluate("e=>{e.value='104';e.dispatchEvent(new Event('input',{bubbles:true}))}")
                expect(frame.locator('#evValue')).to_have_text('104')
                frame.locator('#evChange').evaluate("e=>{e.value='3';e.dispatchEvent(new Event('input',{bubbles:true}))}")
                expect(frame.locator('#evChangeValue')).to_contain_text('+3')
                expect(frame.locator('#scenarioResult')).to_contain_text('batted balls')
                shot(frame.locator('#spaceWrap'),'contact_map');shot(frame.locator('#slice'),'contact_heatmap');shot(frame.locator('#scenario'),'contact_scenario');mark(stage)
                stage='player switch and public season restriction'
                other=choose(665487,2026);require(other['player']['mlbam_id']==665487,'Tatis not loaded')
                expect(page.locator('#player-name')).to_contain_text('Tatis')
                # Complete the intermediate lazy iframe navigation before switching back.
                tatis_name=page.locator('#player-name').inner_text().strip()
                projection_ready(665487,tatis_name)
                require(page.locator('#season option').all_text_contents()==['2026'],'Unexpected public season choices')
                choose(547180,2026)
                expect(page.locator('#player-name')).to_have_text('Bryce Harper')
                iframe.scroll_into_view_if_needed()
                expect(frame.locator('#profileTitle')).to_have_text('Bryce Harper')
                expect(frame.locator('#space')).to_have_attribute('data-compact-default-zoom','1.1')
                require(frame.locator('html').evaluate("e=>getComputedStyle(e).getPropertyValue('--mint').trim()")=='#0b6877','Embedded theme mismatch')
                expect(frame.locator('#profileCount')).to_contain_text('2026');mark(stage)
                stage='Projection Lab deep link and scenario modes'
                link=page.locator('#projection-lab-link');expect(link).to_have_attribute('href','/projection-lab/?mlbam_id=547180')
                proj=projection_ready(547180,'Bryce Harper')
                expect(proj.locator('#workbench')).to_be_visible()
                expect(proj.locator('#player')).to_have_value('547180')
                expect(proj.locator('#out-head')).to_have_text('Bryce Harper')
                expect(proj.locator('#baseline')).not_to_have_text('—')
                baseline=proj.locator('#baseline').inner_text()
                stage='Projection Lab deep link and scenario modes'
                metric=proj.locator('#metric').evaluate('s=>Array.from(s.options).find(o=>!o.disabled && o.value)?.value')
                require(bool(metric),'No editable scenario metric')
                proj.locator('#metric').select_option(metric);proj.locator('#add').click()
                edit=proj.locator('#edit-'+metric);expect(edit).to_be_visible()
                # Select a small permitted nonzero edit within the input's own range.
                change=edit.evaluate('e=>Number(e.max)>0?Math.min(1,Number(e.max)/2):Math.max(-1,Number(e.min)/2)')
                require(change!=0,'No permitted edit range');edit.fill(str(change))
                for mode in ('manual','linked'):
                    proj.locator(f'input[name="mode"][value="{mode}"]').check()
                    proj.locator('#run').click()
                    expect(proj.locator('#error')).to_be_hidden()
                    expect(proj.locator('#summary')).to_contain_text('1 locked')
                    expect(proj.locator('#baseline')).to_have_text(baseline)
                    expect(proj.locator('#scenario')).not_to_have_text('—')
                    shot(proj.locator('.result-card'),'projection_'+mode)
                proj.locator('#reset').click();expect(proj.locator('#summary')).to_contain_text('0 locked')
                expect(proj.locator('#scenario')).to_have_text(baseline)
                require(overflow()<=2,'Projection Lab horizontal overflow');mark(stage)
            except Exception as exc:
                import traceback
                result['failed_stage']=stage;result['error']=type(exc).__name__+': '+str(exc)[:1500]
                result['traceback']=traceback.format_exc()[-4000:]
                result['frame_urls']=[f.url for f in page.frames]
                try: page.screenshot(path=str(out/f'failure_{width}.png'))
                except Exception: pass
            result.update(page_errors=errors,local_http_errors=http_errors,passed=tuple(checks)==EXPECTED_CHECKS and not errors and not http_errors and 'error' not in result)
            results.append(result);context.close()
        browser.close()
    return {'status':'PHASE8_BROWSER_EXTENDED_PASS' if all(r['passed'] for r in results) else 'PHASE8_BROWSER_EXTENDED_FAIL','viewports':results,'scope':'Selected hosted browser flows; no deployment, no model refit, no exhaustive UI combinations. Canvas screenshot review remains separate.'}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--url',default='https://mlb-hitter-dashboard-flask.onrender.com');p.add_argument('--channel',default='');p.add_argument('--output-dir',type=Path,default=Path('phase8_browser_extended'))
    a=p.parse_args();report=run(a.url,a.channel,a.output_dir)
    (a.output_dir/'report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2));raise SystemExit(report['status']!='PHASE8_BROWSER_EXTENDED_PASS')

if __name__=='__main__': main()

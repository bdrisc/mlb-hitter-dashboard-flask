"""Optional local browser smoke audit. Requires Playwright and installed Edge or Chromium."""
from __future__ import annotations
import argparse,json,time
from pathlib import Path
from urllib.parse import urlparse


def run(url, channel, out):
    from playwright.sync_api import sync_playwright
    u=urlparse(url)
    if u.scheme not in ('http','https') or u.hostname not in ('127.0.0.1','localhost','::1'):raise ValueError('Only a loopback server is allowed')
    out.mkdir(parents=True,exist_ok=True); results=[]; errors=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(channel=channel or None,headless=True)
        for width,height in ((1440,900),(1024,768),(390,844)):
            context=browser.new_context(viewport={'width':width,'height':height},device_scale_factor=1)
            page=context.new_page(); events=[]; bad=[]
            page.on('pageerror',lambda e:events.append(str(e)))
            page.on('response',lambda r:bad.append({'path':urlparse(r.url).path,'status':r.status}) if r.status>=400 and urlparse(r.url).hostname==u.hostname else None)
            def profile(action):
                start=time.perf_counter()
                with page.expect_response(lambda r:'/analysis?' in r.url and r.status==200,timeout=30000) as response:
                    action()
                data=response.value.json();page.locator('#profile').wait_for(state='visible',timeout=30000)
                page.wait_for_function("document.querySelector('#loading').hidden",timeout=30000)
                return data,round((time.perf_counter()-start)*1000,1)
            result={'viewport':[width,height]}
            try:
                page.goto(url.rstrip('/')+'/hitter-dashboard',wait_until='domcontentloaded',timeout=30000)
                page.wait_for_function("Array.from(document.querySelector('#season').options).some(x=>x.value==='2026')",timeout=30000)
                if page.locator('#season').input_value()!='2026':page.locator('#season').select_option('2026')
                page.locator('#search').fill('592450')
                page.wait_for_function("Array.from(document.querySelector('#hitter').options).some(x=>x.value==='592450')",timeout=30000)
                page.locator('#hitter').select_option('592450')
                a,ms=profile(lambda:page.locator('#apply-filters').click())
                result['initial_profile_ms']=ms
                page.locator('#discipline-stats').get_by_text('Decision+',exact=True).wait_for()
                result['profile_id_correct']=a['player']['mlbam_id']==592450
                result['model_labels_visible']=page.locator('#discipline-stats').get_by_text('Respected+',exact=True).is_visible()
                result['discipline_text']=page.locator('#discipline-stats').inner_text()
                page.locator('#discipline-stats').screenshot(path=str(out/f'discipline_{width}.png'))
                b,ms=profile(lambda:page.locator('#pitcher-hand').select_option('R'))
                result['filter_ms']=ms;result['filter_correct']=b['filters']['pitcher_hand']=='R' and b['selected_pitches']<=a['selected_pitches']
                result['score_invariance']=a['phase7_scores']==b['phase7_scores']
                r,_=profile(lambda:page.locator('#reset-filters').click());result['reset_correct']=r['selected_pitches']==a['selected_pitches'] and r['is_full_season']
                result['document_overflow_px']=page.evaluate('Math.max(0,document.documentElement.scrollWidth-innerWidth)')
                result['visible_error']=page.locator('#error').is_visible()
                page.screenshot(path=str(out/f'dashboard_{width}.png'),full_page=False)
            except Exception as exc:result['error']=type(exc).__name__+': '+str(exc)[:500]
            result['page_errors']=events;result['local_http_errors']=bad
            result['pass']=not result.get('error') and all(result.get(k) is True for k in ('profile_id_correct','model_labels_visible','filter_correct','score_invariance','reset_correct')) and result.get('document_overflow_px',999)<=2 and not result.get('visible_error') and not events and not bad
            results.append(result);context.close()
        browser.close()
    return {'status':'PHASE8_BROWSER_PASS' if all(x['pass'] for x in results) else 'PHASE8_BROWSER_FAIL','viewports':results,'scope':'Local real browser, Judge 2026 select/filter/reset; not exhaustive frontend interaction coverage.'}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--url',default='http://127.0.0.1:5055');p.add_argument('--channel',default='msedge');p.add_argument('--output-dir',type=Path,default=Path('phase8_browser'));a=p.parse_args();r=run(a.url,a.channel,a.output_dir)
    (a.output_dir/'report.json').write_text(json.dumps(r,indent=2)+'\n',encoding='utf8');print(json.dumps(r,indent=2));raise SystemExit(r['status']!='PHASE8_BROWSER_PASS')
if __name__=='__main__':main()

#!/usr/bin/env python3
"""Optional real-browser flow verification. Requires Playwright and Chromium.
Normal mode uses browser HTTP networking. --render-bridge is provided for
sandboxed Chromium installations that block URL navigation: the DOM/JS runs in
Chromium and an explicit Python binding carries fetch to the real loopback HTTP
server. It does NOT modify or disable browser policies. Backend HTTP security is
separately exercised by tests/test_http.py. Evidence records the chosen mode.
"""
import argparse,http.cookiejar,json,re,shutil,sys,tempfile,threading,urllib.error,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from expertflow.service import Service
from expertflow.server import Server

def attach(page,base):
 jar=http.cookiejar.CookieJar();client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
 def transport(path,options):
  if not path.startswith('/api/'):raise ValueError('Harness only proxies local app APIs')
  req=urllib.request.Request(base+path,data=options.get('body','').encode() if options.get('body') else None,method=options.get('method','GET'),headers=options.get('headers',{}))
  try:
   with client.open(req,timeout=15) as r:return {'status':r.status,'body':r.read().decode()}
  except urllib.error.HTTPError as e:return {'status':e.code,'body':e.read().decode()}
 page.expose_function('efTransport',transport)
 html=(ROOT/'web/index.html').read_text().replace('<script src="/app.js" defer></script>','').replace('<link rel="stylesheet" href="/style.css">','')
 page.set_content(html);page.add_style_tag(content=(ROOT/'web/style.css').read_text())
 page.add_script_tag(content="window.fetch=async(path,opts={})=>{const r=await window.efTransport(path,opts);return {ok:r.status>=200&&r.status<300,status:r.status,json:async()=>JSON.parse(r.body),text:async()=>r.body};};")
 page.add_script_tag(content=(ROOT/'web/app.js').read_text())

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--render-bridge',action='store_true');ap.add_argument('--output',type=Path,default=ROOT/'evidence');ap.add_argument('--browser',default=shutil.which('chromium'));args=ap.parse_args();args.output.mkdir(parents=True,exist_ok=True)
 from playwright.sync_api import sync_playwright,expect
 report={'mode':'chromium DOM + real local HTTP transport binding' if args.render_bridge else 'direct Chromium HTTP','steps':[],'page_errors':[],'screenshots':[]}
 with tempfile.TemporaryDirectory() as tmp:
  service=Service(Path(tmp));server=Server(('127.0.0.1',0),service);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();base='http://127.0.0.1:'+str(server.server_port)
  try:
   with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=args.browser or None,headless=True,args=['--no-sandbox']);page=browser.new_page(viewport={'width':1440,'height':1000},device_scale_factor=1)
    page.on('pageerror',lambda e:report['page_errors'].append(str(e)));page.set_default_timeout(7000)
    def shot(name):page.screenshot(path=str(args.output/name),full_page=True);report['screenshots'].append(name)
    def route(name):
     page.evaluate('(r)=>location.hash=r',name);page.wait_for_timeout(180);expect(page.locator('.page h1')).to_be_visible();assert '暂时无法打开' not in page.locator('.page').inner_text();report['steps'].append('view:'+name)
    def switch(ident):
     page.locator('[data-action="switch"]').click();page.locator('#modal [data-action="demo-login"][data-id="'+ident+'"]').click();expect(page.locator('#modal')).not_to_be_visible();page.wait_for_timeout(150)
    def modal_submit():
     page.locator('#dialog-form button[type="submit"]').click();expect(page.locator('#modal')).not_to_be_visible();page.wait_for_timeout(120)
    if args.render_bridge:attach(page,base)
    else:page.goto(base)
    page.wait_for_selector('[data-action="demo-login"]');shot('01-login.png');page.locator('[data-action="demo-login"][data-id="admin"]').click();expect(page.locator('.page h1')).to_have_text('工作总览');shot('02-overview.png')
    for r in ['projects','experts','quality','settlement','analytics','feedback','integrations','audit','help','account','applications','recruitment','jobs','settings','notifications']:
     route(r)
     assert not page.evaluate('document.documentElement.scrollWidth>innerWidth'),r+' overflow'
     if r in ['experts','quality','settlement','analytics']:shot(r+'.png')
    route('projects');new_project=page.locator('[data-action="new-project"]');expect(new_project).to_be_visible();assert new_project.get_attribute('data-action-id')=='ACT.PROJECT.NEW';new_project.click();page.locator('#f-name').fill('浏览器验收项目');page.locator('#f-redundancy').fill('1');modal_submit();expect(page.locator('.page h1')).to_have_text('浏览器验收项目');pid=page.evaluate('location.hash').split('/')[-1];report['steps'].append('create-project')
    page.locator('[data-action="import"]').click();page.locator('#f-content').fill(json.dumps({'external_id':'BROWSER-001','prompt':'如何避免相同提交重复入账？','response_a':'在服务端使用幂等键和事务唯一约束。','response_b':'只隐藏前端按钮。','split':'train'},ensure_ascii=False));modal_submit();expect(page.locator('.page')).to_contain_text('BROWSER-001');page.locator('[data-action="project-active"]').click();expect(page.locator('[data-action="project-paused"]')).to_be_visible();report['steps'].append('import-and-publish')
    # Explicit admin assignment, not only marketplace self-claim.
    page.locator('[data-action="assign"][data-id="expert1"]').click();page.locator('input[name="task_ids"]').first.check();modal_submit();report['steps'].append('assign-to-qualified-expert')
    switch('expert1');route('assignments');page.locator('tr').filter(has_text='BROWSER-001').locator('a').click();expect(page.locator('#work-form')).to_be_visible();page.locator('input[name="label"][value="A"]').check()
    for i in range(3):page.locator(f'input[name="rubric_{i}"][value="1"]').check()
    rationale='回答 A 明确要求服务端幂等键、唯一约束与事务，能够防止并发请求产生重复账本。';page.locator('#f-rationale').fill(rationale);page.locator('[data-action="save-draft"]').click();expect(page.locator('#save-status')).to_contain_text('已保存');shot('03-workbench.png');tid=page.evaluate('location.hash').split('/')[-1]
    route('assignments');page.locator('tr').filter(has_text='BROWSER-001').locator('a').click();expect(page.locator('#f-rationale')).to_have_value(rationale);report['steps'].append('save-and-reopen-draft')
    page.locator('[data-action="compare-layout"]').click();expect(page.locator('.answer-grid')).to_have_class(re.compile(r'stacked'));expect(page.locator('.answer-card[data-letter="a"]')).to_be_attached();expect(page.locator('.answer-card[data-letter="b"]')).to_be_attached();expect(page.locator('.answer-card[data-letter="b"]')).to_be_visible();page.locator('[data-action="quote-evidence"][data-id="response_a"]').click();expect(page.locator('#f-rationale')).to_contain_text('幂等键');report['steps'].append('compare-layout-and-evidence-quote')
    page.locator('#work-form button[type="submit"]').click();expect(page.locator('#work-form')).not_to_be_visible();report['steps'].append('submit-work')
    switch('reviewer');route('quality');page.locator('.review-card').filter(has_text='BROWSER-001').locator('a[href^="#reviews/"]').click();expect(page.locator('#f-decision')).to_be_visible();assert page.locator('#f-decision').input_value()=='';page.locator('#f-note').fill('已核对幂等键与事务边界，结论和证据满足验收条件。');page.locator('#f-decision').select_option('accepted');page.locator('[data-action="review-submit"]').click();expect(page.locator('.page h1')).to_have_text('质量中心');report['steps'].append('review-and-ledger-generation')
    admin=service.user('admin');final=service.task_detail(admin,tid);assert final['status']=='completed';assert 'chosen' in service.export_data(admin,pid,'dpo')
    switch('admin');route('settlement');row=page.locator('tr').filter(has_text='浏览器验收项目');row.locator('input').check();page.locator('[data-action="create-batch"]').click();page.wait_for_timeout(180);report['steps'].append('prepare-payment-batch')
    batch=next(b for b in service.ledger(admin)['batches'] if b['total_cents']==500)
    switch('finance');route('settlement');page.locator('[data-action="confirm-batch"][data-id="'+batch['id']+'"]').click();page.locator('#f-external_ref').fill('BROWSER-MOCK-RECEIPT-001');page.locator('#f-confirmation').fill('已核验外部付款凭证');modal_submit();assert next(b for b in service.ledger(admin)['batches'] if b['id']==batch['id'])['status']=='externally_paid';report['steps'].append('independent-receipt-confirmation-no-transfer')
    switch('applicant');route('qualification');page.locator('[data-action="exam"][data-id="general"]').click()
    for name in ['g1','g2','g3']:page.locator(f'input[name="{name}"][value="1"]').check()
    modal_submit();report['steps'].append('qualification-exam');switch('admin');route('experts');page.locator('[data-action="application"]').click();assert page.locator('#f-decision').input_value()=='';page.locator('#f-note').fill('已核实申请背景，允许参加通用评测项目。');page.locator('#f-decision').select_option('approved');modal_submit();report['steps'].append('approve-expert-application')
    route('projects');page.locator('a[href="#project/'+pid+'"]').first.click();page.wait_for_timeout(160);page.locator('[data-action="config"]').click();page.locator('#f-reward').fill('7');modal_submit();expect(page.locator('.page')).to_contain_text('规则 v2');report['steps'].append('versioned-rule-update')
    page.evaluate('(p)=>location.hash="projects/"+p+"/rules/2"', pid);page.wait_for_timeout(250);expect(page.locator('.page h1')).to_contain_text('规则');page.locator('#diff-from').select_option('1');page.locator('#diff-to').select_option('2');page.locator('[data-action="rules-diff"]').click();expect(page.locator('#rules-diff-result')).to_contain_text('单份报酬');report['steps'].append('rules-diff-names-reward')
    page.keyboard.press('Control+k');expect(page.locator('#modal')).to_contain_text('转到');page.locator('#command-search').fill('质量');expect(page.locator('#palette-list button').filter(has_text='质量中心')).to_be_visible();page.locator('[data-action="close-modal"]').click();report['steps'].append('command-palette-role-nav')
    page.evaluate('(p)=>location.hash="projects/"+p+"/imports/new"', pid);page.wait_for_timeout(200);expect(page.locator('.page h1')).to_have_text('导入预检');page.locator('#f-content').fill(json.dumps({'external_id':'PREVIEW-001','prompt':'预检不应先公开','response_a':'甲','response_b':'乙'},ensure_ascii=False));page.locator('[data-action="import-preview"]').click();expect(page.locator('#import-preview-result')).to_contain_text('预检没有写入任务');report['steps'].append('import-preview-does-not-publish')
    route('recruitment');page.locator('#f-title').fill('浏览器招募');page.locator('#f-body').fill('只公开岗位要求，不包含任何项目样本或标准答案。');page.locator('[data-action="recruit-save"][data-id="published"]').click();expect(page.locator('.page')).to_contain_text('浏览器招募');report['steps'].append('publish-recruitment')
    route('jobs');expect(page.locator('.page h1')).to_have_text('后台作业');route('settings');expect(page.locator('[data-action="health-check"]')).to_be_visible();expect(page.locator('[data-action="restore-validate"]')).to_be_visible();page.locator('[data-action="backup"]').click();expect(page.locator('#restore-file')).to_be_visible();page.locator('[data-action="health-check"]').click();expect(page.locator('#modal')).to_contain_text('productionReady');page.locator('[data-action="close-modal"]').click();page.locator('[data-action="restore-validate"]').click();expect(page.locator('#restore-result')).to_contain_text('没有被替换');report['steps'].append('settings-health-and-restore-validate')
    # Narrow viewport checks include all non-empty operator pages.
    page.set_viewport_size({'width':390,'height':844})
    for r in ['overview','projects','quality','settlement','analytics','experts','integrations']:
     route(r);assert not page.evaluate('document.documentElement.scrollWidth>innerWidth'),r+' mobile overflow'
    route('overview');shot('04-mobile-overview.png');page.locator('[data-action="menu"]').click();page.wait_for_timeout(250);assert page.locator('.sidebar').evaluate('(e)=>e.getBoundingClientRect().x')>=-1;report['steps'].append('responsive-390px-navigation')
    assert not report['page_errors'],report['page_errors'];report['passed']=True;report['task_completed']=True;report['external_payments_executed']=False;browser.close()
  finally:server.shutdown();server.server_close();thread.join()
 (args.output/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

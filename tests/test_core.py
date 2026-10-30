"""Business, security, state-machine and export regression tests (standard library)."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json,os,sqlite3,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from expertflow.service import Service,DEMO_PASSWORD
from expertflow.security import Problem,check_password
from expertflow.quality import EXAMS,aggregate,crowdkit_available
from expertflow.integrations import labelllm_export_row,labelllm_import

class CoreTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.master=tempfile.TemporaryDirectory();cls.template=Service(Path(cls.master.name)/'template')
 @classmethod
 def tearDownClass(cls):cls.master.cleanup()
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)
  self.template.db.backup(self.path/'expertflow.sqlite3');self.s=Service(self.path)
  self.admin=self.s.user('admin');self.reviewer=self.s.user('reviewer');self.finance=self.s.user('finance');self.e1=self.s.user('expert1');self.e2=self.s.user('expert2')
 def tearDown(self):self.tmp.cleanup()
 def problem(self,status,fn,*args,**kwargs):
  with self.assertRaises(Problem) as c:fn(*args,**kwargs)
  self.assertEqual(c.exception.status,status,c.exception.message)
 def project(self,tt='preference',n=1,**config):
  conf={'redundancy':n,'min_seconds':0,'budget_cents':100000,**config}
  p=self.s.create_project(self.admin,{'name':'独立测试项目','domain':'general','task_type':tt,'config':conf})['id']
  return p
 def task(self,p,ident='UNIT-001',**extra):
  d={'external_id':ident,'prompt':'怎样确保任务提交不重复？ '+ident,'response_a':'服务端事务和唯一约束。','response_b':'只需禁用前端按钮。',**extra}
  return self.s.import_tasks(self.admin,p,{'items':[d]})['task_ids'][0]
 def publish(self,p):self.s.project_status(self.admin,p,{'status':'active'})
 def submit(self,t,user=None,label='A',**extra):
  user=user or self.e1;a=self.s.claim(user,t)['id'];detail=self.s.task_detail(user,t);conf=detail['config']
  data={'label':label,'rationale':'依据原始题目逐项验证，服务端事务与唯一约束可以防止并发重入。','rubric':{x:1 for x in conf['criteria']},**extra}
  epoch=(detail.get('assignment') or {}).get('lease_epoch')
  if epoch:data['lease_epoch']=epoch
  return self.s.submit(user,a,data)['id']
 def accept(self,sid):self.s.review(self.reviewer,sid,{'decision':'accepted','note':'已核对证据与规则，结论符合验收标准。'})
 def test_seed_and_restart_are_idempotent(self):
  before=self.s.analytics(self.admin);self.s=Service(self.path);after=self.s.analytics(self.admin)
  self.assertEqual(before['task_count'],30);self.assertEqual(before['submission_count'],after['submission_count']);self.assertTrue(self.s.audit_log(self.admin,True)['valid'])
 def test_password_hash_and_login(self):
  with self.s.db.transaction() as c:h=c.execute("SELECT password FROM users WHERE id='admin'").fetchone()[0]
  self.assertNotIn(DEMO_PASSWORD,h);self.assertTrue(check_password(DEMO_PASSWORD,h))
  r=self.s.auth_login({'email':self.admin['email'],'password':DEMO_PASSWORD});u,csrf=self.s.authenticate(r['token']);self.assertEqual(u['id'],'admin');self.assertEqual(csrf,r['csrf'])
 def test_failed_login_throttles(self):
  for _ in range(8):self.problem(401,self.s.auth_login,{'email':self.admin['email'],'password':'invalid-password'})
  self.problem(429,self.s.auth_login,{'email':self.admin['email'],'password':DEMO_PASSWORD})
 def test_registration_needs_review_and_domain_exam(self):
  session=self.s.register({'name':'测试专家','email':'unit@example.test','password':'StrongPassword2026','bio':'具有软件工程与评测经验，申请加入平台。','domains':['general'],'consent':True})
  u,_=self.s.authenticate(session['token']);self.problem(403,self.s.available,u)
  self.s.take_exam(u,{'domain':'general','answers':{q['id']:q['answer'] for q in EXAMS['general']}})
  u=self.s.user(u['id']);self.assertEqual(u['status'],'pending');self.assertIn('general',u['certified'])
  app=next(a for a in self.s.experts(self.admin)['applications'] if a['user_id']==u['id'])
  self.s.application_review(self.admin,app['id'],{'decision':'approved','note':'已审核申请背景与任务参与授权。'})
  self.assertTrue(self.s.available(self.s.user(u['id'])))
 def test_exam_no_answer_keys_and_attempt_limit(self):
  u=self.s.user('applicant');d=self.s.qualification(u);self.assertNotIn('answer',json.dumps(d['exams']))
  answers={q['id']:q['answer'] for q in EXAMS['coding']}
  for _ in range(3):self.s.take_exam(u,{'domain':'coding','answers':answers})
  self.problem(429,self.s.take_exam,u,{'domain':'coding','answers':answers})
 def test_non_admin_cannot_create_project(self):self.problem(403,self.s.create_project,self.e1,{'name':'越权测试'})
 def test_finance_cannot_view_task_or_expert_network(self):
  p=self.project();t=self.task(p);self.problem(403,self.s.task_detail,self.finance,t);self.problem(403,self.s.experts,self.finance)
 def test_config_input_and_cents_validation(self):
  self.problem(400,self.s.create_project,self.admin,{'name':'无效配置','config':[]})
  self.problem(400,self.s.create_project,self.admin,{'name':'无效配置','config':{'reward_cents':1.5}})
 def test_import_transaction_rolls_back_on_bad_row(self):
  p=self.project();self.problem(400,self.s.import_tasks,self.admin,p,{'items':[{'prompt':'good','response_a':'A','response_b':'B'},{'prompt':''}]})
  self.assertEqual(self.s.project_detail(self.admin,p)['stats']['tasks'],0)
 def test_import_budget_and_duplicate_guard(self):
  p=self.project(budget_cents=500,reward_cents=500);t=self.task(p)
  self.problem(400,self.task,p,'UNIT-002')
  r=self.s.import_tasks(self.admin,p,{'items':[{'external_id':'UNIT-001','prompt':'ignored'}]});self.assertEqual(r['skipped'],1)
 def test_csv_import(self):
  p=self.project();r=self.s.import_tasks(self.admin,p,{'format':'csv','content':'external_id,prompt,response_a,response_b,split\nCSV-01,hello,correct,incorrect,train\n'})
  self.assertEqual(r['created'],1)
 def test_exact_duplicate_cross_split_rejected(self):
  p=self.project();self.task(p,'DUP-01',prompt='相同题目',split='train')
  self.problem(400,self.task,p,'DUP-02',prompt='相同题目',split='eval')
 def test_task_versions_and_reward_snapshot(self):
  p=self.project(reward_cents=700);t1=self.task(p);cfg=self.s.project_detail(self.admin,p)['config'];cfg['reward_cents']=900
  self.s.update_config(self.admin,p,{'expected_version':1,'config':cfg});t2=self.task(p,'UNIT-002')
  self.assertEqual(self.s.task_detail(self.admin,t1)['config']['reward_cents'],700);self.assertEqual(self.s.task_detail(self.admin,t2)['version'],2)
  self.problem(409,self.s.update_config,self.admin,p,{'expected_version':1,'config':cfg})
 def test_claim_qualification(self):
  p=self.s.create_project(self.admin,{'name':'软件工程领域','domain':'coding'})['id'];t=self.task(p);self.publish(p)
  self.problem(403,self.s.claim,self.s.user('expert3'),t)
 def test_claim_concurrency_last_slot(self):
  p=self.project();t=self.task(p);self.publish(p)
  def claim(u):
   try:return self.s.claim(u,t)['id']
   except Problem as e:return e.status
  with ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(claim,[self.e1,self.e2]))
  self.assertEqual(sum(isinstance(x,str) for x in r),1);self.assertIn(409,r)
 def test_claim_retry_is_idempotent(self):
  p=self.project();t=self.task(p);self.publish(p);a=self.s.claim(self.e1,t);b=self.s.claim(self.e1,t)
  self.assertEqual(a['id'],b['id']);self.assertTrue(b['existing'])
 def test_draft_persists_and_expert_isolation(self):
  p=self.project(n=2);t=self.task(p,gold_label='A');self.publish(p);a=self.s.claim(self.e1,t)['id']
  epoch=self.s.task_detail(self.e1,t)['assignment']['lease_epoch']
  self.s.draft(self.e1,a,{'label':'A','rationale':'尚未写完的草稿','lease_epoch':epoch});self.problem(403,self.s.task_detail,self.e2,t);self.problem(403,self.s.draft,self.e2,a,{'rationale':'forged','lease_epoch':epoch})
  d=Service(self.path).task_detail(self.e1,t);self.assertEqual(d['assignment']['draft']['label'],'A');self.assertNotIn('gold_label',d)
 def test_expiry_reclaims_capacity(self):
  p=self.project();t=self.task(p);self.publish(p);a=self.s.claim(self.e1,t)['id']
  with self.s.db.transaction(True) as c:c.execute('UPDATE assignments SET expires_at=? WHERE id=?',(time.time()-1,a))
  self.problem(409,self.s.draft,self.e1,a,{'label':'A'});self.s.claim(self.e2,t)
  with self.s.db.transaction() as c:self.assertEqual(c.execute('SELECT state FROM assignments WHERE id=?',(a,)).fetchone()[0],'expired')
 def test_release_then_reclaim(self):
  p=self.project();t=self.task(p);self.publish(p);a=self.s.claim(self.e1,t)['id'];self.s.release(self.e1,a)
  self.assertEqual(self.s.claim(self.e1,t)['id'],a)
 def test_pause_stops_new_claim_not_existing_submission(self):
  p=self.project(n=2);t=self.task(p);self.publish(p);a=self.s.claim(self.e1,t)['id'];self.s.project_status(self.admin,p,{'status':'paused'})
  self.problem(409,self.s.claim,self.e2,t);conf=self.s.task_detail(self.e1,t)['config']
  epoch=self.s.task_detail(self.e1,t)['assignment']['lease_epoch']
  self.s.submit(self.e1,a,{'label':'A','rationale':'足够具体的证据和判断理由。','rubric':{k:1 for k in conf['criteria']},'lease_epoch':epoch})
 def test_submit_replay_blocked_and_no_ledger_before_acceptance(self):
  p=self.project();t=self.task(p);self.publish(p);sid=self.submit(t);a=self.s.task_detail(self.e1,t)['assignment']['id']
  self.problem(409,self.s.submit,self.e1,a,{});self.assertFalse(any(l['project_id']==p for l in self.s.ledger(self.admin)['entries']))
 def test_review_replay_cannot_duplicate_ledger(self):
  p=self.project();t=self.task(p);self.publish(p);sid=self.submit(t);self.accept(sid)
  self.problem(409,self.s.review,self.reviewer,sid,{'decision':'accepted','note':'不应重复通过本次作业。'})
  self.assertEqual(len([x for x in self.s.ledger(self.admin)['entries'] if x['project_id']==p]),1)
 def test_disagreement_requires_adjudication(self):
  p=self.project(n=2);t=self.task(p);self.publish(p);a=self.submit(t,self.e1,'A');b=self.submit(t,self.e2,'B');self.accept(a);self.accept(b)
  self.assertEqual(self.s.task_detail(self.admin,t)['status'],'adjudication');self.assertEqual(self.s.export_data(self.admin,p,'dpo'),'')
  self.s.adjudicate(self.reviewer,t,{'submission_id':a,'note':'根据逐项证据对照，选择提供服务端幂等机制的答案。'})
  self.assertEqual(self.s.task_detail(self.admin,t)['final_label'],'A');self.assertEqual(len(self.s.export_data(self.admin,p,'dpo').splitlines()),1)
 def test_rework_preserves_history(self):
  p=self.project();t=self.task(p);self.publish(p);sid=self.submit(t);self.s.review(self.reviewer,sid,{'decision':'rejected','note':'请补充唯一约束的具体证据。'})
  new=self.submit(t,label='B');self.accept(new);d=self.s.task_detail(self.e1,t)
  self.assertEqual(len(d['submissions']),2);self.assertEqual(d['submissions'][0]['revision'],2)
 def test_appeal_requires_independent_reviewer(self):
  p=self.project();t=self.task(p);self.publish(p);sid=self.submit(t);self.s.review(self.reviewer,sid,{'decision':'rejected','note':'请补充题目中的执行边界。'})
  ap=self.s.appeal(self.e1,sid,{'reason':'原答案已清楚说明执行边界，申请另一位审核员复核。'})['id']
  self.problem(403,self.s.resolve_appeal,self.reviewer,ap,{'decision':'overturned','note':'重新审核后同意通过。'})
  self.problem(409,self.submit,t)
  self.s.resolve_appeal(self.admin,ap,{'decision':'overturned','note':'已独立核查，原提交满足验收条件。'})
  self.assertEqual(self.s.task_detail(self.e1,t)['assignment']['state'],'accepted')
 def test_abandoned_rework_reclaims_slot_without_deleting_history(self):
  p=self.project();t=self.task(p);self.publish(p);sid=self.submit(t)
  self.s.review(self.reviewer,sid,{'decision':'rejected','note':'需要补充对约束执行顺序的论据。'})
  aid=self.s.task_detail(self.e1,t)['assignment']['id']
  self.s.reclaim(self.admin,aid,{'reason':'专家暂时无法继续修订，保留历史并回收任务名额。'})
  self.s.claim(self.e2,t);self.assertTrue(self.s.task_detail(self.admin,t)['submissions'])
  self.problem(409,self.s.appeal,self.e1,sid,{'reason':'名额回收后不应该再提交申诉。'})
 def test_reclaim_never_cancels_accepted_work(self):
  p=self.project();t=self.task(p);self.publish(p);sid=self.submit(t);self.accept(sid)
  aid=self.s.task_detail(self.e1,t)['assignment']['id']
  self.problem(409,self.s.reclaim,self.admin,aid,{'reason':'不能通过回收取消已验收的专家报酬。'})
 def test_ledger_expert_scope(self):
  self.assertTrue(all(e['user_id']=='expert1' for e in self.s.ledger(self.e1)['entries']))
  self.assertEqual(self.s.ledger(self.e1)['batches'],[])
 def test_batch_two_person_confirmation_and_retry(self):
  es=[e['id'] for e in self.s.ledger(self.admin)['entries'] if e['status']=='payable'][:2]
  b=self.s.create_batch(self.admin,{'ledger_ids':es})['id'];payload={'external_ref':'TEST-TRANSFER-01','confirmation':'已核验外部付款凭证'}
  self.problem(403,self.s.confirm_batch,self.admin,b,payload);self.assertTrue(self.s.confirm_batch(self.finance,b,payload)['no_transfer_executed'])
  self.assertTrue(self.s.confirm_batch(self.finance,b,payload)['idempotent']);self.problem(409,self.s.create_batch,self.admin,{'ledger_ids':es})
 def test_batch_cancellation_releases_items(self):
  e=next(e for e in self.s.ledger(self.admin)['entries'] if e['status']=='payable');b=self.s.create_batch(self.admin,{'ledger_ids':[e['id']]})['id'];self.s.cancel_batch(self.finance,b)
  self.assertEqual(next(x for x in self.s.ledger(self.admin)['entries'] if x['id']==e['id'])['status'],'payable')
 def test_gold_never_exported_as_final_data(self):
  p=self.project();t=self.task(p,gold_label='A');self.publish(p);self.accept(self.submit(t))
  self.assertEqual(self.s.export_data(self.admin,p,'jsonl'),'');self.assertNotIn('gold_label',self.s.export_data(self.admin,p,'labelllm'))
 def test_eval_never_exported_to_training(self):
  p=self.project();t=self.task(p,split='eval');self.publish(p);self.accept(self.submit(t))
  self.assertEqual(self.s.export_data(self.admin,p,'dpo'),'');self.assertEqual(self.s.export_data(self.admin,p,'sft'),'');self.assertTrue(self.s.export_data(self.admin,p,'eval'))
 def test_dpo_excludes_ties(self):
  p=self.project();t=self.task(p);self.publish(p);self.accept(self.submit(t,label='TIE'));self.assertEqual(self.s.export_data(self.admin,p,'dpo'),'')
 def test_text_sft_export(self):
  p=self.project('text');t=self.task(p);self.publish(p);self.accept(self.submit(t,label='COMPLETE',answer='事务把多次写入作为一个原子操作提交或回滚。'))
  r=json.loads(self.s.export_data(self.admin,p,'sft'));self.assertEqual(r['messages'][1]['role'],'assistant')
 def test_prediction_missing_counts_against_full_accuracy(self):
  p=next(p for p in self.s.projects(self.admin) if p['name'].startswith('代码助手'))['id']
  r=self.s.create_experiment(self.admin,{'name':'低覆盖预测测试','project_id':p,'predictions':[{'model':'M','external_id':'CODE-001','label':'A'}]})
  self.assertEqual(r['evaluation_size'],3);self.assertAlmostEqual(r['models'][0]['accuracy'],1/3);self.assertEqual(r['models'][0]['accuracy_on_covered'],1)
 def test_prediction_duplicate_rejected(self):
  p=next(p for p in self.s.projects(self.admin) if p['name'].startswith('代码助手'))['id'];v={'model':'M','external_id':'CODE-001','label':'A'}
  self.problem(400,self.s.create_experiment,self.admin,{'name':'重复样本预测','project_id':p,'predictions':[v,v]})
 def test_feedback_round_trip_and_authorization(self):
  f=self.s.feedback(self.e1,{'category':'bug','content':'任务页面需要显示更具体的保存状态。'})['id']
  self.problem(403,self.s.feedback,self.e2,{'status':'resolved','response':'未经授权关闭反馈。'},f)
  self.s.feedback(self.admin,{'status':'resolved','response':'已增加草稿保存状态，请重新验证。'},f)
  self.assertEqual(next(x for x in self.s.feedback(self.e1) if x['id']==f)['status'],'resolved')
 def test_attachment_magic_and_access(self):
  self.problem(400,self.s.upload,self.admin,{'filename':'bad.png','content_base64':base64.b64encode(b'<script>bad</script>').decode()})
  content=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf1sAAAAASUVORK5CYII=')
  f=self.s.upload(self.admin,{'filename':'tiny.png','content_base64':base64.b64encode(content).decode()})
  self.problem(403,self.s.attachment,self.e1,f['id']);p=self.project();t=self.task(p,attachment_ids=[f['id']]);self.publish(p);self.s.claim(self.e1,t)
  self.assertEqual(self.s.attachment(self.e1,f['id'])[1],content)
 def test_audit_detects_mutation(self):
  self.assertTrue(self.s.audit_log(self.admin,True)['valid'])
  with self.s.db.transaction(True) as c:c.execute("UPDATE audit SET action='tampered' WHERE id=1")
  self.assertFalse(self.s.audit_log(self.admin,True)['valid'])
 def test_password_change_revokes_sessions(self):
  session=self.s.auth_demo({'id':'expert1'});self.s.change_password(self.e1,{'current_password':DEMO_PASSWORD,'new_password':'NewPassWord2026'})
  self.assertEqual(self.s.authenticate(session['token']),(None,None))
 def test_suspend_revokes_session_and_releases_claim(self):
  p=self.project();t=self.task(p);self.publish(p);self.s.claim(self.e1,t);session=self.s.auth_demo({'id':'expert1'})
  self.s.user_status(self.admin,'expert1',{'status':'suspended','reason':'测试停止作业与撤销会话。'})
  self.assertEqual(self.s.authenticate(session['token']),(None,None));self.s.claim(self.e2,t)
 def test_local_mode_no_demo_accounts(self):
  local=Service(self.path/'local','local');self.assertTrue((self.path/'local/bootstrap-credentials.txt').exists());self.problem(403,local.auth_demo,{'id':'admin'})
  with local.db.transaction() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM users').fetchone()[0],1)
 def test_mode_mixing_and_incomplete_bootstrap_rejected(self):
  self.problem(400,Service,self.path,'local')
  with self.s.db.transaction(True) as c:c.execute("DELETE FROM meta WHERE key='bootstrap_complete'")
  self.problem(409,Service,self.path)
 def test_native_majority_tie_and_dedupe(self):
  r=aggregate([{'task':'t','worker':'w1','label':'A'},{'task':'t','worker':'w1','label':'A'},{'task':'t','worker':'w2','label':'B'}],'native')
  self.assertEqual(r['tasks']['t']['votes'],2);self.assertIsNone(r['tasks']['t']['label'])
 @unittest.skipUnless(crowdkit_available(),'Optional Crowd-Kit runtime not installed; no upstream-runtime claim.')
 def test_optional_crowdkit_runtime(self):
  r=aggregate([{'task':'t','worker':'w','label':'A'}],'crowdkit');self.assertEqual(r['engine'],'crowdkit.MajorityVote')
 def test_labelllm_schema_round_trip(self):
  row=labelllm_export_row({'id':'t','external_id':'ex','version':1},{'prompt':'题目','response_a':'回答A','response_b':'回答B','split':'train','context':'背景'})
  self.assertEqual(len(row['conversation']),3);self.assertEqual(row['conversation'][1]['parent_id'],row['conversation'][0]['message_id'])
  out=labelllm_import(json.dumps(row,ensure_ascii=False))[0];self.assertEqual(out['response_b'],'回答B');self.assertEqual(out['context'],'背景')
 def test_labelllm_multi_turn_refused(self):
  with self.assertRaises(ValueError):labelllm_import(json.dumps({'conversation':[{'message_type':'send','content':'1'},{'message_type':'send','content':'2'}]}))
 def test_outbox_opt_in_and_no_prompt_or_review_note(self):
  p=self.project();t=self.task(p,trace_id='external-trace');self.publish(p);sid=self.submit(t);self.accept(sid)
  with self.s.db.transaction() as c:payload=c.execute('SELECT payload FROM outbox').fetchone()[0]
  self.assertNotIn('rationale',payload);self.assertNotIn('已核对',payload);self.assertNotIn(self.e1['email'],payload)
  with patch.dict(os.environ,{'EXPERTFLOW_ALLOW_EXTERNAL_SYNC':'0'}):r=self.s.sync_integrations(self.admin)
  self.assertEqual(r['results'][0]['state'],'failed')

if __name__=='__main__':unittest.main()

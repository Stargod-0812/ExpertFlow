"""Loopback HTTP checks for health, reset privacy, assist, import preview, and job guards."""
import http.cookiejar,json,tempfile,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from expertflow.server import Server
from expertflow.service import Service

class HTTPV2Tests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory();cls.s=Service(Path(cls.tmp.name));cls.server=Server(('127.0.0.1',0),cls.s)
  cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start();cls.port=cls.server.server_port;cls.base='http://127.0.0.1:'+str(cls.port)
 @classmethod
 def tearDownClass(cls):cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.tmp.cleanup()
 def setUp(self):self.client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));self.csrf=None
 def request(self,path,method='GET',body=None,headers=None):
  h={'Content-Type':'application/json'} if method in ('POST','PATCH') else {}
  if self.csrf:h['X-CSRF-Token']=self.csrf
  h.update(headers or {});data=json.dumps(body if body is not None else {}).encode() if method in ('POST','PATCH') else None
  r=urllib.request.Request(self.base+path,data=data,headers=h,method=method)
  try:
   with self.client.open(r,timeout=5) as resp:return resp.status,resp.read(),dict(resp.headers)
  except urllib.error.HTTPError as e:return e.code,e.read(),dict(e.headers)
 def login(self,ident='admin'):
  code,body,_h=self.request('/api/auth/demo','POST',{'id':ident});self.assertEqual(code,200,body);self.csrf=json.loads(body)['csrf'];return json.loads(body)
 def test_health_version_not_production_ready(self):
  code,body,_h=self.request('/api/health');self.assertEqual(code,200,body);payload=json.loads(body)
  self.assertEqual(payload['version'],'2.0.0');self.assertIs(payload['productionReady'],False)
 def test_password_reset_hides_account_existence(self):
  known_code,known_body,_=self.request('/api/auth/reset','POST',{'email':'admin@expertflow.local'})
  missing_code,missing_body,_=self.request('/api/auth/reset','POST',{'email':'missing@example.test'})
  self.assertEqual(known_code,200,known_body);self.assertEqual(missing_code,200,missing_body)
  known=json.loads(known_body);missing=json.loads(missing_body)
  self.assertEqual(known['message'],missing['message']);self.assertIs(known['delivered'],False);self.assertIs(missing['delivered'],False)
  self.assertNotIn('admin@expertflow.local',known_body.decode());self.assertNotIn('missing@example.test',missing_body.decode())
  self.assertNotIn('不存在',known['message']);self.assertEqual(set(known),set(missing))
 def test_admin_assist_stays_disabled(self):
  self.login('admin');code,body,_h=self.request('/api/assist','POST',{})
  self.assertEqual(code,200,body);self.assertIs(json.loads(body)['enabled'],False)
 def test_import_preview_leaves_task_count_at_zero(self):
  self.login('admin')
  code,body,_h=self.request('/api/projects','POST',{'name':'预检不入库'});self.assertEqual(code,200,body);ident=json.loads(body)['id']
  line=json.dumps({'external_id':'PREV-1','prompt':'预检题目','response_a':'甲','response_b':'乙'},ensure_ascii=False)
  code,body,_h=self.request('/api/projects/'+ident+'/import-preview','POST',{'format':'jsonl','content':line})
  self.assertEqual(code,200,body)
  code,body,_h=self.request('/api/projects/'+ident);self.assertEqual(code,200,body)
  detail=json.loads(body);self.assertEqual(detail['stats']['tasks'],0);self.assertEqual(detail['tasks'],[])
 def test_job_idempotency_replays_same_id_and_conflicts(self):
  self.login('admin');body={'kind':'maintenance.expire','payload':{}};headers={'Idempotency-Key':'idem-http-v2-01'}
  code1,body1,_=self.request('/api/jobs','POST',body,headers);code2,body2,_=self.request('/api/jobs','POST',body,headers)
  self.assertEqual(code1,200,body1);self.assertEqual(code2,200,body2)
  self.assertEqual(json.loads(body1)['id'],json.loads(body2)['id'])
  code3,body3,_=self.request('/api/jobs','POST',{'kind':'maintenance.expire','payload':{'extra':1}},headers)
  self.assertEqual(code3,409,body3)
 def test_expert_cannot_enqueue_maintenance_job(self):
  self.login('expert1');code,body,_h=self.request('/api/jobs','POST',{'kind':'maintenance.expire','payload':{}})
  self.assertEqual(code,403,body)

if __name__=='__main__':unittest.main()

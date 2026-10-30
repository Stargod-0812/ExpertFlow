"""Real loopback HTTP tests: sessions, CSRF, origin, public surface and integration contract."""
import base64,http.client,http.cookiejar,json,os,tempfile,threading,unittest,urllib.request,urllib.error
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from expertflow.server import Server
from expertflow.service import Service
from expertflow.integrations import send_score

class HTTPTests(unittest.TestCase):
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
  h.update(headers or {});data=json.dumps(body or {}).encode() if method in ('POST','PATCH') else None
  r=urllib.request.Request(self.base+path,data=data,headers=h,method=method)
  try:
   with self.client.open(r,timeout=5) as resp:return resp.status,resp.read(),dict(resp.headers)
  except urllib.error.HTTPError as e:return e.code,e.read(),dict(e.headers)
 def login(self,id='admin'):
  code,body,h=self.request('/api/auth/demo','POST',{'id':id});self.assertEqual(code,200);self.csrf=json.loads(body)['csrf'];return h
 def test_public_health_production_flag(self):
  c,b,h=self.request('/api/health');self.assertEqual(c,200);self.assertFalse(json.loads(b)['productionReady'])
 def test_private_api_requires_session(self):self.assertEqual(self.request('/api/projects')[0],401)
 def test_login_cookie_security_and_csrf(self):
  h=self.login();self.assertIn('HttpOnly',h['Set-Cookie']);self.assertIn('SameSite=Strict',h['Set-Cookie']);self.csrf=None
  self.assertEqual(self.request('/api/projects','POST',{'name':'无令牌'})[0],403)
 def test_cross_origin_rejected(self):
  self.login();self.assertEqual(self.request('/api/feedback','POST',{'content':'cross site'},{'Origin':'https://attacker.example'})[0],403)
 def test_same_origin_allowed(self):
  self.login();self.assertEqual(self.request('/api/feedback','POST',{'content':'真实 HTTP 验证反馈','category':'bug'},{'Origin':self.base})[0],200)
 def test_dns_rebinding_host_rejected(self):
  conn=http.client.HTTPConnection('127.0.0.1',self.port);conn.request('GET','/api/health',headers={'Host':'attacker.example:'+str(self.port)})
  self.assertEqual(conn.getresponse().status,403);conn.close()
 def test_static_path_allowlist_and_csp(self):
  c,b,h=self.request('/');self.assertEqual(c,200);self.assertIn("script-src 'self'",h['Content-Security-Policy']);self.assertEqual(self.request('/../expertflow/service.py')[0],404)
 def test_non_json_write_denied(self):
  self.login();self.assertEqual(self.request('/api/feedback','POST',{'content':'bad type'},{'Content-Type':'text/plain'})[0],415)
 def test_expert_cannot_download_ledger(self):
  self.login('expert1');self.assertEqual(self.request('/api/payouts/export')[0],403);self.assertEqual(self.request('/api/experts')[0],403)
 def test_logout_revokes_session(self):
  self.login();self.assertEqual(self.request('/api/auth/logout','POST')[0],200);self.assertEqual(self.request('/api/me')[0],401)
 def test_csv_download_real_content_type(self):
  self.login();c,b,h=self.request('/api/payouts/export');self.assertEqual(c,200);self.assertIn('text/csv',h['Content-Type']);self.assertIn('attachment;',h['Content-Disposition'])
 def test_invalid_json_nonfinite_rejected(self):
  self.login();req=urllib.request.Request(self.base+'/api/projects',data=b'{"name":NaN}',headers={'Content-Type':'application/json','X-CSRF-Token':self.csrf})
  with self.assertRaises(urllib.error.HTTPError) as e:self.client.open(req)
  self.assertEqual(e.exception.code,400)

class MockScores(BaseHTTPRequestHandler):
 events=[];redirect=False
 def do_POST(self):
  data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
  self.events.append({'path':self.path,'auth':self.headers.get('Authorization'),'body':data})
  self.send_response(302 if self.redirect else 201)
  if self.redirect:self.send_header('Location','https://must-not-follow.invalid')
  self.end_headers();self.wfile.write(b'{}')
 def log_message(self,*args):pass

class IntegrationContractTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.server=ThreadingHTTPServer(('127.0.0.1',0),MockScores);cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
 @classmethod
 def tearDownClass(cls):cls.server.shutdown();cls.server.server_close();cls.thread.join()
 def env(self):return {'EXPERTFLOW_ALLOW_EXTERNAL_SYNC':'1','LANGFUSE_BASE_URL':'http://127.0.0.1:'+str(self.server.server_port),'LANGFUSE_PUBLIC_KEY':'pk-test','LANGFUSE_SECRET_KEY':'sk-test'}
 def test_score_auth_method_endpoint_payload_contract(self):
  score={'id':'stable-unit-score','traceId':'trace-unit','name':'human-acceptance','value':1,'dataType':'BOOLEAN'}
  with patch.dict(os.environ,self.env()):send_score(score)
  e=MockScores.events[-1];self.assertEqual(e['path'],'/api/public/scores');self.assertEqual(e['body'],score);self.assertEqual(e['auth'],'Basic '+base64.b64encode(b'pk-test:sk-test').decode())
 def test_external_sync_requires_opt_in(self):
  with patch.dict(os.environ,{**self.env(),'EXPERTFLOW_ALLOW_EXTERNAL_SYNC':'0'}):
   with self.assertRaises(RuntimeError):send_score({})
 def test_remote_http_refused(self):
  with patch.dict(os.environ,{**self.env(),'LANGFUSE_BASE_URL':'http://remote.example'}):
   with self.assertRaises(ValueError):send_score({})
 def test_redirect_is_not_followed(self):
  MockScores.redirect=True
  try:
   with patch.dict(os.environ,self.env()):
    with self.assertRaises(ValueError):send_score({})
  finally:MockScores.redirect=False
 def test_embedded_credentials_refused(self):
  with patch.dict(os.environ,{**self.env(),'LANGFUSE_BASE_URL':'https://user:password@remote.example'}):
   with self.assertRaises(ValueError):send_score({})

if __name__=='__main__':unittest.main()

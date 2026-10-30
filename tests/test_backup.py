import json,tempfile,unittest,zipfile
from pathlib import Path
from expertflow.service import Service
from scripts.backup import backup
from scripts.restore import restore
class BackupTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.s=Service(self.root/'source');self.s.auth_demo({'id':'admin'})
 def tearDown(self):self.tmp.cleanup()
 def test_snapshot_restore_and_sessions_removed(self):
  z=self.root/'snapshot.zip';backup(self.root/'source',z);restore(z,self.root/'restored');r=Service(self.root/'restored');self.assertEqual(r.analytics(r.user('admin'))['task_count'],30)
  with r.db.transaction() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],0)
  self.assertTrue(r.audit_log(r.user('admin'),True)['valid'])
 def test_existing_destination_never_overwritten(self):
  z=self.root/'snapshot.zip';backup(self.root/'source',z)
  with self.assertRaises(ValueError):restore(z,self.root/'source')
  with self.assertRaises(ValueError):backup(self.root/'source',z)
 def test_archive_tampering_rejected(self):
  z=self.root/'snapshot.zip';backup(self.root/'source',z)
  with zipfile.ZipFile(z) as original,zipfile.ZipFile(self.root/'bad.zip','w') as bad:
   for name in original.namelist():bad.writestr(name,b'changed' if name=='expertflow.sqlite3' else original.read(name))
  with self.assertRaises(ValueError):restore(self.root/'bad.zip',self.root/'bad-restore')
 def test_path_traversal_refused(self):
  z=self.root/'badpath.zip'
  with zipfile.ZipFile(z,'w') as w:
   w.writestr('manifest.json',json.dumps({'format':'expertflow-backup-v1','files':{'expertflow.sqlite3':'','../outside.txt':''}}));w.writestr('expertflow.sqlite3','');w.writestr('../outside.txt','')
  with self.assertRaises(ValueError):restore(z,self.root/'new')

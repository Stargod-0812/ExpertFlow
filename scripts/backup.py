#!/usr/bin/env python3
"""Create a consistent local snapshot. Stop the app before invoking this script.
Database and attachments are sensitive: this is NOT an encrypted backup.
"""
import contextlib
import argparse,hashlib,json,sqlite3,sys,tempfile,time,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from expertflow.db import Database,verify_audit

def backup(source:Path,destination:Path):
 source=source.resolve();destination=destination.resolve()
 if not (source/'expertflow.sqlite3').is_file():raise ValueError('数据目录缺少 expertflow.sqlite3')
 if destination.exists():raise ValueError('备份文件已存在；请使用新的文件名，避免覆盖')
 with tempfile.TemporaryDirectory() as tmp:
  dbcopy=Path(tmp)/'expertflow.sqlite3';Database(source/'expertflow.sqlite3').backup(dbcopy)
  db=Database(dbcopy)
  with db.transaction(True) as c:
   integrity=c.execute('PRAGMA integrity_check').fetchone()[0]
   if integrity!='ok':raise ValueError('数据库完整性检查失败：'+integrity)
   audit=verify_audit(c)
   if not audit['valid']:raise ValueError('审计链检查失败，不生成已验证备份')
   c.execute('DELETE FROM sessions')
   attachment_ids=[r[0] for r in c.execute('SELECT id FROM attachments')]
   mode=c.execute("SELECT value FROM meta WHERE key='mode'").fetchone()[0]
  # Flush SQLite WAL to make the archive self-contained.
  with contextlib.closing(sqlite3.connect(dbcopy)) as c:c.execute('PRAGMA wal_checkpoint(TRUNCATE)')
  files={'expertflow.sqlite3':dbcopy}
  for ident in attachment_ids:
   p=source/'attachments'/ident
   if not p.is_file():raise ValueError('缺少已引用附件：'+ident)
   files['attachments/'+ident]=p
  manifest={'format':'expertflow-backup-v1','created_at':time.time(),'mode':mode,'sessions_removed':True,'audit_checked':audit['checked'],
            'files':{name:hashlib.sha256(p.read_bytes()).hexdigest() for name,p in files.items()}}
  destination.parent.mkdir(parents=True,exist_ok=True)
  with zipfile.ZipFile(destination,'x',zipfile.ZIP_DEFLATED) as z:
   for name,p in files.items():z.write(p,name)
   z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
  try:destination.chmod(0o600)
  except OSError:pass
 return manifest

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--data-dir',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--app-stopped',action='store_true');a=p.parse_args()
 if not a.app_stopped:raise SystemExit('请停止应用后添加 --app-stopped。附件与数据库跨文件一致性依赖停机备份。')
 try:r=backup(a.data_dir,a.output)
 except (ValueError,OSError,sqlite3.Error) as e:raise SystemExit(str(e))
 print(f'备份完成: {a.output}\n文件数: {len(r["files"])}\n会话已移除。备份包含账号密码哈希与业务数据，请加密保管。')
if __name__=='__main__':main()

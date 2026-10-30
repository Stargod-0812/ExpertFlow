#!/usr/bin/env python3
"""Restore a trusted ExpertFlow backup to a NEW directory; never overwrite data."""
import contextlib
import argparse,hashlib,json,re,sqlite3,sys,tempfile,zipfile,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from expertflow.db import Database,verify_audit

def restore(archive:Path,destination:Path):
 if destination.exists():raise ValueError('目标目录已存在。恢复只允许创建新目录，防止覆盖原数据。')
 with zipfile.ZipFile(archive) as z,tempfile.TemporaryDirectory() as tmp:
  names=z.namelist()
  if len(names)!=len(set(names)):raise ValueError('备份包含重复文件名')
  if sum(i.file_size for i in z.infolist())>500*1024*1024:raise ValueError('备份解压后超过本地恢复上限 500 MB')
  manifest=json.loads(z.read('manifest.json'));files=manifest.get('files',{})
  if manifest.get('format')!='expertflow-backup-v1' or set(names)!=set(files)|{'manifest.json'}:raise ValueError('备份清单无效')
  if 'expertflow.sqlite3' not in files:raise ValueError('备份缺少数据库')
  for name,digest in files.items():
   if name!='expertflow.sqlite3' and not re.fullmatch(r'attachments/[a-f0-9]{64}',name):raise ValueError('不允许的备份路径')
   content=z.read(name)
   if hashlib.sha256(content).hexdigest()!=digest:raise ValueError('文件校验失败：'+name)
   target=Path(tmp)/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
  db=Database(Path(tmp)/'expertflow.sqlite3')
  with db.transaction(True) as c:
   if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or not verify_audit(c)['valid']:raise ValueError('数据库或审计链校验失败')
   c.execute('DELETE FROM sessions')
  with contextlib.closing(sqlite3.connect(db.path)) as c:c.execute('PRAGMA wal_checkpoint(TRUNCATE)')
  destination.parent.mkdir(parents=True,exist_ok=True);shutil.copytree(tmp,destination)
 return manifest

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('archive',type=Path);p.add_argument('--data-dir',type=Path,required=True);a=p.parse_args()
 try:r=restore(a.archive,a.data_dir)
 except (ValueError,OSError,KeyError,zipfile.BadZipFile,sqlite3.Error) as e:raise SystemExit(str(e))
 print(f'恢复完成: {a.data_dir}\n使用原账号密码重新登录。\n启动: python3 run.py --mode {r["mode"]} --data-dir "{a.data_dir}"')
if __name__=='__main__':main()

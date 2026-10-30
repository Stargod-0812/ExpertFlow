"""SQLite persistence, explicit write transactions and append-only audit chain."""
from __future__ import annotations
import contextlib
import hashlib
import json
import sqlite3
import time
from pathlib import Path

SCHEMA = '''
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
 id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,name TEXT NOT NULL,password TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','expert','reviewer','finance')),
 status TEXT NOT NULL DEFAULT 'pending',domains TEXT NOT NULL DEFAULT '[]',
 certified TEXT NOT NULL DEFAULT '[]',bio TEXT NOT NULL DEFAULT '',created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),
 csrf TEXT NOT NULL,expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS auth_attempts(key TEXT NOT NULL,created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS auth_attempts_idx ON auth_attempts(key,created_at);
CREATE TABLE IF NOT EXISTS applications(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),
 statement TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',review_note TEXT,
 reviewer_id TEXT REFERENCES users(id),created_at REAL NOT NULL,reviewed_at REAL);
CREATE TABLE IF NOT EXISTS exam_attempts(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),
 domain TEXT NOT NULL,score REAL NOT NULL,passed INTEGER NOT NULL,created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT NOT NULL,
 domain TEXT NOT NULL,task_type TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft',version INTEGER NOT NULL DEFAULT 1,
 config TEXT NOT NULL,created_by TEXT NOT NULL REFERENCES users(id),created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS project_versions(project_id TEXT NOT NULL REFERENCES projects(id),version INTEGER NOT NULL,
 config TEXT NOT NULL,created_at REAL NOT NULL,PRIMARY KEY(project_id,version));
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),
 external_id TEXT NOT NULL,payload TEXT NOT NULL,gold_label TEXT,config TEXT NOT NULL,version INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'open',final_label TEXT,final_submission_id TEXT,adjudication_note TEXT,
 adjudicated_by TEXT REFERENCES users(id),created_at REAL NOT NULL,completed_at REAL,
 UNIQUE(project_id,external_id));
CREATE TABLE IF NOT EXISTS assignments(id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(id),
 user_id TEXT NOT NULL REFERENCES users(id),state TEXT NOT NULL,claimed_at REAL NOT NULL,expires_at REAL NOT NULL,
 draft TEXT NOT NULL DEFAULT '{}',reward_cents INTEGER NOT NULL,UNIQUE(task_id,user_id));
CREATE TABLE IF NOT EXISTS submissions(id TEXT PRIMARY KEY,assignment_id TEXT NOT NULL REFERENCES assignments(id),
 revision INTEGER NOT NULL,label TEXT NOT NULL,rationale TEXT NOT NULL,answer TEXT NOT NULL DEFAULT '',
 rubric TEXT NOT NULL,flags TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',created_at REAL NOT NULL,
 UNIQUE(assignment_id,revision));
CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY,submission_id TEXT NOT NULL REFERENCES submissions(id),
 reviewer_id TEXT NOT NULL REFERENCES users(id),decision TEXT NOT NULL,note TEXT NOT NULL,created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS appeals(id TEXT PRIMARY KEY,submission_id TEXT NOT NULL UNIQUE REFERENCES submissions(id),
 user_id TEXT NOT NULL REFERENCES users(id),reason TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'open',
 resolution TEXT,reviewer_id TEXT REFERENCES users(id),created_at REAL NOT NULL,resolved_at REAL);
CREATE TABLE IF NOT EXISTS payout_batches(id TEXT PRIMARY KEY,status TEXT NOT NULL DEFAULT 'prepared',
 total_cents INTEGER NOT NULL,created_by TEXT NOT NULL REFERENCES users(id),created_at REAL NOT NULL,
 external_ref TEXT UNIQUE,acknowledged_at REAL,acknowledged_by TEXT REFERENCES users(id));
CREATE TABLE IF NOT EXISTS ledger(id TEXT PRIMARY KEY,assignment_id TEXT NOT NULL UNIQUE REFERENCES assignments(id),
 submission_id TEXT NOT NULL REFERENCES submissions(id),user_id TEXT NOT NULL REFERENCES users(id),
 project_id TEXT NOT NULL REFERENCES projects(id),amount_cents INTEGER NOT NULL CHECK(amount_cents >= 0),
 status TEXT NOT NULL DEFAULT 'payable',batch_id TEXT REFERENCES payout_batches(id),created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,actor_id TEXT,action TEXT NOT NULL,
 entity_id TEXT NOT NULL,details TEXT NOT NULL,created_at REAL NOT NULL,prev_hash TEXT NOT NULL,hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feedback(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),
 category TEXT NOT NULL,content TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'open',response TEXT,
 created_at REAL NOT NULL,updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY,kind TEXT NOT NULL,payload TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending',attempts INTEGER NOT NULL DEFAULT 0,error TEXT,
 created_at REAL NOT NULL,delivered_at REAL);
CREATE TABLE IF NOT EXISTS attachments(id TEXT PRIMARY KEY,filename TEXT NOT NULL,mime TEXT NOT NULL,
 size INTEGER NOT NULL,created_by TEXT NOT NULL REFERENCES users(id),created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS experiments(id TEXT PRIMARY KEY,name TEXT NOT NULL,project_id TEXT NOT NULL REFERENCES projects(id),
 report TEXT NOT NULL,created_by TEXT NOT NULL REFERENCES users(id),created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS tasks_project_idx ON tasks(project_id,status);
CREATE INDEX IF NOT EXISTS assignments_user_idx ON assignments(user_id,state);
CREATE INDEX IF NOT EXISTS submissions_assignment_idx ON submissions(assignment_id,revision);
CREATE INDEX IF NOT EXISTS ledger_status_idx ON ledger(status,user_id);
CREATE TABLE IF NOT EXISTS draft_archive(
 id INTEGER PRIMARY KEY AUTOINCREMENT, assignment_id TEXT NOT NULL, content TEXT NOT NULL,
 reason TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS command_receipts(
 user_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, payload_hash TEXT NOT NULL,
 response TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY(user_id, idempotency_key));
CREATE TABLE IF NOT EXISTS lease_epochs(
 assignment_id TEXT NOT NULL, epoch INTEGER NOT NULL, active INTEGER NOT NULL,
 created_at REAL NOT NULL, PRIMARY KEY(assignment_id, epoch));
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL,
 result TEXT, error TEXT, actor_id TEXT, attempts INTEGER NOT NULL DEFAULT 0,
 created_at REAL NOT NULL, started_at REAL, finished_at REAL, lease_until REAL);
CREATE TABLE IF NOT EXISTS notifications(
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
 entity_ref TEXT, read_at REAL, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS notifications_user_idx ON notifications(user_id, created_at);
CREATE TABLE IF NOT EXISTS datasets(
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL, version INTEGER NOT NULL, status TEXT NOT NULL,
 manifest_hash TEXT NOT NULL, item_count INTEGER NOT NULL, created_by TEXT NOT NULL,
 created_at REAL NOT NULL, note TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
 UNIQUE(project_id, version));
CREATE TABLE IF NOT EXISTS task_holds(
 task_id TEXT PRIMARY KEY, previous_status TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS payment_evidence(
 id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, external_ref TEXT NOT NULL,
 amount_cents INTEGER NOT NULL CHECK(amount_cents>=0), recorded_by TEXT NOT NULL, created_at REAL NOT NULL,
 UNIQUE(batch_id, external_ref));
CREATE TABLE IF NOT EXISTS import_batches(
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL, status TEXT NOT NULL, summary TEXT NOT NULL,
 created_by TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS recruitment(
 id TEXT PRIMARY KEY, title TEXT NOT NULL, domain TEXT NOT NULL, status TEXT NOT NULL,
 capacity INTEGER NOT NULL, body TEXT NOT NULL, created_by TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS ledger_adjustments(
 id TEXT PRIMARY KEY, ledger_id TEXT NOT NULL, amount_cents INTEGER NOT NULL, reason TEXT NOT NULL,
 status TEXT NOT NULL, requested_by TEXT NOT NULL, approved_by TEXT, created_at REAL NOT NULL, resolved_at REAL);
CREATE TABLE IF NOT EXISTS password_resets(
 id TEXT PRIMARY KEY, email TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL, note TEXT NOT NULL);
'''

def dumps(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

def audit_hash(prev, actor, action, entity, details, timestamp):
    return hashlib.sha256(dumps([prev,actor,action,entity,details,timestamp]).encode()).hexdigest()

class Database:
    def __init__(self, path: Path):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with contextlib.closing(self.connect()) as c:
            c.executescript(SCHEMA)
            c.execute("INSERT OR IGNORE INTO meta VALUES('schema_version','1')")
            c.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
            cols=[r[1] for r in c.execute('PRAGMA table_info(datasets)')]
            if cols and 'body' not in cols:
                c.execute("ALTER TABLE datasets ADD COLUMN body TEXT NOT NULL DEFAULT ''")
            submission_cols=[r[1] for r in c.execute('PRAGMA table_info(submissions)')]
            if submission_cols and 'quotes' not in submission_cols:
                c.execute("ALTER TABLE submissions ADD COLUMN quotes TEXT NOT NULL DEFAULT '[]'")

    def connect(self):
        c=sqlite3.connect(self.path,timeout=15,isolation_level=None)
        c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('PRAGMA busy_timeout=15000')
        return c

    @contextlib.contextmanager
    def transaction(self,write=False):
        c=self.connect()
        try:
            c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def backup(self,destination:Path):
        destination=Path(destination)
        destination.parent.mkdir(parents=True,exist_ok=True)
        with contextlib.closing(self.connect()) as source,contextlib.closing(sqlite3.connect(destination)) as target:
            source.backup(target)


def audit(c,actor,action,entity,details=None):
    prev=c.execute('SELECT hash FROM audit ORDER BY id DESC LIMIT 1').fetchone()
    prev=prev['hash'] if prev else '0'*64
    at=time.time(); detail=dumps(details or {})
    digest=audit_hash(prev,actor,action,entity,detail,at)
    c.execute('INSERT INTO audit(actor_id,action,entity_id,details,created_at,prev_hash,hash) VALUES(?,?,?,?,?,?,?)',
              (actor,action,entity,detail,at,prev,digest))

def verify_audit(c):
    prev='0'*64; count=0
    for r in c.execute('SELECT * FROM audit ORDER BY id'):
        expected=audit_hash(prev,r['actor_id'],r['action'],r['entity_id'],r['details'],r['created_at'])
        if r['prev_hash']!=prev or r['hash']!=expected:
            return {'valid':False,'checked':count,'broken_id':r['id']}
        prev=r['hash']; count+=1
    return {'valid':True,'checked':count,'head':prev,
            'note':'本地哈希链完整性检查；不能防御拥有数据库写权限者整体重写，不等同外部可信审计。'}

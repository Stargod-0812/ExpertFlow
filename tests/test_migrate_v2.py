"""已有 SQLite 被当前代码再次打开后，新表补齐且旧行仍在。

没有单独构造纯 1.0 库：手写一份只有 1.0 核心表的空文件必须复制
expertflow.db.SCHEMA，列定义一变测试就会误失败。这里的数据全部来自当前
Service 的 demo 初始化。第二个用例只按表名删掉后加的空表，并把
meta.schema_version 拨回 '1'，用来走同一条 executescript 补表路径。
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from expertflow.service import Service

# Database.__init__ 通过 executescript(SCHEMA) 补这些表。只列名字，不复制建表语句。
V2_TABLES = (
    'draft_archive',
    'jobs',
    'notifications',
    'datasets',
    'payment_evidence',
    'command_receipts',
    'lease_epochs',
)

# 同一次脚本里、1.0 核心表之后的其余附加表。第二个用例一并卸掉，避免库里还留着新表。
OTHER_ADDITIVE_TABLES = (
    'import_batches',
    'recruitment',
    'ledger_adjustments',
    'password_resets',
)


def _connect(db_path):
    con = sqlite3.connect(db_path)
    con.execute('PRAGMA busy_timeout=15000')
    return con


def _counts(db_path):
    con = _connect(db_path)
    try:
        users = con.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        tasks = con.execute('SELECT COUNT(*) FROM tasks').fetchone()[0]
        return users, tasks
    finally:
        con.close()


def _table_names(con):
    return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _schema_version(con):
    row = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    return None if row is None else row[0]


class MigrateV2Tests(unittest.TestCase):
    def test_reopen_demo_sqlite_keeps_rows_and_has_v2_tables(self):
        """demo 文件关闭后再打开：新表在，用户数与任务数不变，审计链仍 valid。

        此用例没有单独构造纯 1.0 库。
        """
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            first = Service(data_dir, 'demo')
            with first.db.transaction() as c:
                user_count = c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
                task_count = c.execute('SELECT COUNT(*) FROM tasks').fetchone()[0]
            admin = first.user('admin')
            before = first.audit_log(admin, True)
            db_path = first.db.path
            del first

            self.assertGreater(user_count, 0)
            self.assertGreater(task_count, 0)
            self.assertTrue(before['valid'])
            self.assertGreater(before['checked'], 0)

            second = Service(data_dir, 'demo')
            con = _connect(db_path)
            try:
                present = _table_names(con)
                for name in V2_TABLES:
                    self.assertIn(name, present)
                self.assertEqual(_schema_version(con), '2')
                users_after = con.execute('SELECT COUNT(*) FROM users').fetchone()[0]
                tasks_after = con.execute('SELECT COUNT(*) FROM tasks').fetchone()[0]
                admin_email = con.execute("SELECT email FROM users WHERE id='admin'").fetchone()[0]
            finally:
                con.close()

            self.assertEqual(users_after, user_count)
            self.assertEqual(tasks_after, task_count)
            self.assertEqual(admin_email, 'admin@expertflow.local')
            after = second.audit_log(second.user('admin'), True)
            self.assertTrue(after['valid'])
            self.assertEqual(after['checked'], before['checked'])

    def test_stripped_additive_tables_reappear_without_rewriting_rows(self):
        """卸掉附加表并把 schema_version 改回 1 后再打开。不是手写的纯 1.0 库。"""
        tables = V2_TABLES + OTHER_ADDITIVE_TABLES
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            first = Service(data_dir, 'demo')
            with first.db.transaction() as c:
                user_count = c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
                task_count = c.execute('SELECT COUNT(*) FROM tasks').fetchone()[0]
                user_ids = [row[0] for row in c.execute('SELECT id FROM users ORDER BY id')]
                task_ids = [row[0] for row in c.execute('SELECT id FROM tasks ORDER BY id')]
            before = first.audit_log(first.user('admin'), True)
            db_path = first.db.path
            del first

            self.assertGreater(user_count, 0)
            self.assertGreater(task_count, 0)
            self.assertTrue(before['valid'])

            con = _connect(db_path)
            try:
                con.execute('PRAGMA foreign_keys=OFF')
                con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                for name in tables:
                    con.execute(f'DROP TABLE IF EXISTS "{name}"')
                updated = con.execute(
                    "UPDATE meta SET value='1' WHERE key='schema_version'"
                ).rowcount
                con.commit()
                con.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                present = _table_names(con)
                version = _schema_version(con)
            finally:
                con.close()

            self.assertEqual(updated, 1)
            self.assertEqual(version, '1')
            for name in tables:
                self.assertNotIn(name, present)

            second = Service(data_dir, 'demo')
            con = _connect(db_path)
            try:
                present = _table_names(con)
                for name in V2_TABLES:
                    self.assertIn(name, present)
                self.assertEqual(_schema_version(con), '2')
                users_after = con.execute('SELECT COUNT(*) FROM users').fetchone()[0]
                tasks_after = con.execute('SELECT COUNT(*) FROM tasks').fetchone()[0]
                user_ids_after = [row[0] for row in con.execute('SELECT id FROM users ORDER BY id')]
                task_ids_after = [row[0] for row in con.execute('SELECT id FROM tasks ORDER BY id')]
            finally:
                con.close()

            self.assertEqual(users_after, user_count)
            self.assertEqual(tasks_after, task_count)
            self.assertEqual(user_ids_after, user_ids)
            self.assertEqual(task_ids_after, task_ids)
            after = second.audit_log(second.user('admin'), True)
            self.assertTrue(after['valid'])
            self.assertEqual(after['checked'], before['checked'])

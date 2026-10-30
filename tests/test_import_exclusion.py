"""Partial import is opt-in: exclude_invalid must be boolean True."""
import json
import tempfile
import unittest
from pathlib import Path

from expertflow.security import Problem
from expertflow.service import Service


def mixed_jsonl():
    return '\n'.join([
        json.dumps({
            'external_id': 'GOOD-1',
            'prompt': '怎样保留到期草稿？',
            'response_a': '到期只释放作业权，原稿留在服务端。',
            'response_b': '到期时清空草稿。',
        }, ensure_ascii=False),
        json.dumps({
            'external_id': 'BAD-1',
            'prompt': '',
            'response_a': '甲',
            'response_b': '乙',
        }, ensure_ascii=False),
    ])


class ImportExclusionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.master = tempfile.TemporaryDirectory()
        cls.template = Service(Path(cls.master.name) / 'template')

    @classmethod
    def tearDownClass(cls):
        cls.master.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.template.db.backup(self.path / 'expertflow.sqlite3')
        self.s = Service(self.path)
        self.admin = self.s.user('admin')

    def tearDown(self):
        self.tmp.cleanup()

    def project(self):
        conf = {'redundancy': 1, 'min_seconds': 0, 'budget_cents': 100000, 'reward_cents': 500}
        return self.s.create_project(self.admin, {
            'name': '导入排除测试', 'domain': 'general', 'task_type': 'preference', 'config': conf,
        })['id']

    def task_count(self, project):
        return self.s.project_detail(self.admin, project)['stats']['tasks']

    def test_mixed_jsonl_without_flag_rolls_back(self):
        project = self.project()
        with self.assertRaises(Problem) as caught:
            self.s.import_tasks(self.admin, project, {'format': 'jsonl', 'content': mixed_jsonl()})
        self.assertIn('题目', caught.exception.message)
        self.assertEqual(self.task_count(project), 0)

    def test_exclude_invalid_true_imports_good_row_and_audits_exclusion(self):
        project = self.project()
        result = self.s.import_tasks(self.admin, project, {
            'format': 'jsonl', 'content': mixed_jsonl(), 'exclude_invalid': True,
        })
        self.assertEqual(result['created'], 1)
        self.assertEqual(result['skipped'], 0)
        self.assertEqual(len(result['excluded']), 1)
        self.assertEqual(result['excluded'][0]['index'], 1)
        self.assertEqual(result['excluded'][0]['external_id'], 'BAD-1')
        self.assertIn('题目', result['excluded'][0]['message'])
        self.assertEqual(self.task_count(project), 1)
        external_ids = [task['external_id'] for task in self.s.project_detail(self.admin, project)['tasks']]
        self.assertEqual(external_ids, ['GOOD-1'])
        imported = next(
            row for row in self.s.audit_log(self.admin)
            if row['action'] == 'tasks.imported' and row['entity_id'] == project)
        self.assertEqual(imported['details']['created'], 1)
        self.assertEqual(imported['details']['skipped'], 0)
        self.assertEqual(imported['details']['excluded'], result['excluded'])

    def test_exclude_invalid_string_true_still_rolls_back(self):
        project = self.project()
        with self.assertRaises(Problem) as caught:
            self.s.import_tasks(self.admin, project, {
                'format': 'jsonl', 'content': mixed_jsonl(), 'exclude_invalid': 'true',
            })
        self.assertIn('题目', caught.exception.message)
        self.assertNotEqual(caught.exception.message, '排除错误行之后没有可导入的任务')
        self.assertEqual(self.task_count(project), 0)

    def test_all_invalid_rows_fail_when_nothing_remains(self):
        project = self.project()
        content = '\n'.join([
            json.dumps({'external_id': 'BAD-1', 'prompt': ''}, ensure_ascii=False),
            json.dumps({'external_id': 'BAD-2', 'prompt': ''}, ensure_ascii=False),
        ])
        with self.assertRaises(Problem) as caught:
            self.s.import_tasks(self.admin, project, {
                'format': 'jsonl', 'content': content, 'exclude_invalid': True,
            })
        self.assertEqual(caught.exception.message, '排除错误行之后没有可导入的任务')
        self.assertEqual(self.task_count(project), 0)


if __name__ == '__main__':
    unittest.main()

"""Preview budget, completed-task quarantine, and source-group training isolation."""
import unittest
from pathlib import Path
import tempfile
from expertflow.security import Problem
from expertflow.service import Service


class DeliveryTruthTests(unittest.TestCase):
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
        self.reviewer = self.s.user('reviewer')
        self.e1 = self.s.user('expert1')

    def tearDown(self):
        self.tmp.cleanup()

    def problem(self, status, fn, *args, **kwargs):
        with self.assertRaises(Problem) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.status, status, caught.exception.message)

    def project(self, **config):
        conf = {'redundancy': 1, 'min_seconds': 0, 'budget_cents': 500, 'reward_cents': 500, **config}
        return self.s.create_project(self.admin, {
            'name': '交付口径', 'domain': 'general', 'task_type': 'preference', 'config': conf})['id']

    def accept(self, project, ident, prompt, **extra):
        if self.s.project_detail(self.admin, project)['status'] == 'draft':
            self.s.import_tasks(self.admin, project, {'items': [{
                'external_id': ident, 'prompt': prompt, 'response_a': '甲', 'response_b': '乙', **extra}]})
            self.s.project_status(self.admin, project, {'status': 'active'})
        else:
            self.s.import_tasks(self.admin, project, {'items': [{
                'external_id': ident, 'prompt': prompt, 'response_a': '甲', 'response_b': '乙', **extra}]})
        task = next(t['id'] for t in self.s.project_detail(self.admin, project)['tasks'] if t['external_id'] == ident)
        claimed = self.s.claim(self.e1, task)
        conf = self.s.task_detail(self.e1, task)['config']
        submission = self.s.submit(self.e1, claimed['id'], {
            'label': 'A', 'rationale': '回答甲足以作为这一条的验收依据。',
            'rubric': {name: 1 for name in conf['criteria']}, 'lease_epoch': claimed['lease_epoch']})['id']
        self.s.review(self.reviewer, submission, {'decision': 'accepted', 'note': '劳动符合约定。'})
        return task

    def test_preview_flags_budget_and_missing_attachment(self):
        project = self.project()
        body = '\n'.join([
            '{"external_id":"B1","prompt":"预算内","response_a":"甲","response_b":"乙"}',
            '{"external_id":"B2","prompt":"预算外","response_a":"甲","response_b":"乙"}',
            '{"external_id":"B3","prompt":"缺附件","response_a":"甲","response_b":"乙","attachment_ids":["missing-file"]}',
        ])
        preview = self.s.preview_import(self.admin, project, {'format': 'jsonl', 'content': body})
        by_id = {row['external_id']: row for row in preview['rows']}
        self.assertEqual(by_id['B1']['status'], 'ready')
        self.assertEqual(by_id['B2']['status'], 'error')
        self.assertIn('预算', by_id['B2']['messages'][0])
        self.assertEqual(by_id['B3']['status'], 'error')
        self.assertIn('附件', by_id['B3']['messages'][0])
        self.assertEqual(self.s.project_detail(self.admin, project)['stats']['tasks'], 0)

    def test_quarantine_removes_completed_task_from_live_export(self):
        project = self.project(budget_cents=2000)
        task = self.accept(project, 'Q1', '完成后仍可隔离')
        self.assertIn('Q1', self.s.export_data(self.admin, project, 'jsonl'))
        self.s.quarantine_task(self.admin, task, {'reason': '这条已完成样本先退出交付。'})
        self.assertNotIn('Q1', self.s.export_data(self.admin, project, 'jsonl'))
        restored = self.s.restore_task(self.admin, task, {'reason': '核对后放回完成集。'})
        self.assertEqual(restored['status'], 'completed')
        self.assertIn('Q1', self.s.export_data(self.admin, project, 'jsonl'))

    def test_source_group_blocks_training_export(self):
        project = self.project(budget_cents=5000)
        self.accept(project, 'TR', '训练侧', split='train', source_group='family-1')
        self.accept(project, 'EV', '评测侧', split='eval', source_group='family-1')
        training = self.s.export_data(self.admin, project, 'dpo')
        self.assertNotIn('TR', training)
        self.assertNotIn('EV', training)
        current = self.s.export_data(self.admin, project, 'jsonl')
        self.assertIn('TR', current)
        self.assertIn('EV', current)
        labelllm = self.s.export_data(self.admin, project, 'labelllm')
        self.assertNotIn('TR', labelllm)
        self.assertNotIn('训练侧', labelllm)
        self.assertIn('EV', labelllm)
        tasks = self.s.export_data(self.admin, project, 'tasks')
        self.assertIn('TR', tasks)
        self.assertIn('"training_blocked":true', tasks)


if __name__ == '__main__':
    unittest.main()

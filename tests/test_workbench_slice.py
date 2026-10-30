"""Quote spans, task pages, import-error reports, and source-group preview warnings."""
import csv
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from expertflow.security import Problem
from expertflow.service import Service


class WorkbenchSliceTests(unittest.TestCase):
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
        self.e2 = self.s.user('expert2')

    def tearDown(self):
        self.tmp.cleanup()

    def problem(self, status, fn, *args):
        with self.assertRaises(Problem) as caught:
            fn(*args)
        self.assertEqual(caught.exception.status, status, caught.exception.message)
        return caught.exception

    def project(self, **config):
        conf = {'redundancy': 1, 'min_seconds': 0, 'budget_cents': 5000, 'reward_cents': 500, **config}
        return self.s.create_project(self.admin, {
            'name': '工作台切片', 'domain': 'general', 'task_type': 'preference', 'config': conf})['id']

    def publish(self, project):
        if self.s.project_detail(self.admin, project)['status'] == 'draft':
            self.s.project_status(self.admin, project, {'status': 'active'})

    def test_quotes_are_hashed_to_the_source_and_bound_to_the_claimant(self):
        project = self.project()
        response_a = '甲' + ('补' * 250)
        task = self.s.import_tasks(self.admin, project, {'items': [{
            'external_id': 'Q1', 'prompt': '引用必须落在原文上',
            'response_a': response_a, 'response_b': '乙'}]})['task_ids'][0]
        self.publish(project)
        claimed = self.s.claim(self.e1, task)
        quote = {'source': 'response_a', 'start': 0, 'end': 1}
        self.s.draft(self.e1, claimed['id'], {'lease_epoch': claimed['lease_epoch'], 'quotes': [quote]})
        stored = self.s.task_detail(self.e1, task)['assignment']['draft']['quotes'][0]
        self.assertEqual(stored['sha256'], hashlib.sha256(response_a[:1].encode()).hexdigest())
        self.problem(400, self.s.draft, self.e1, claimed['id'], {
            'lease_epoch': claimed['lease_epoch'],
            'quotes': [{'source': 'response_a', 'start': True, 'end': 1}]})
        self.problem(400, self.s.draft, self.e1, claimed['id'], {
            'lease_epoch': claimed['lease_epoch'],
            'quotes': [{'source': 'response_a', 'start': len(response_a) - 1, 'end': len(response_a) + 1}]})
        self.problem(400, self.s.draft, self.e1, claimed['id'], {
            'lease_epoch': claimed['lease_epoch'],
            'quotes': [{'source': 'response_a', 'start': 0, 'end': 241}]})
        self.problem(409, self.s.draft, self.e1, claimed['id'], {
            'lease_epoch': claimed['lease_epoch'],
            'quotes': [{'source': 'response_a', 'start': 0, 'end': 1, 'sha256': '0' * 64}]})
        self.problem(403, self.s.draft, self.e2, claimed['id'], {
            'lease_epoch': claimed['lease_epoch'], 'quotes': [quote]})
        config = self.s.task_detail(self.e1, task)['config']
        self.s.submit(self.e1, claimed['id'], {
            'label': 'A', 'rationale': '回答甲给出了可核对的约束，足以说明这份判断。',
            'rubric': {name: 1 for name in config['criteria']},
            'lease_epoch': claimed['lease_epoch'], 'quotes': [quote]})
        detail = self.s.task_detail(self.admin, task)
        self.assertEqual(detail['submissions'][0]['quotes'][0]['source'], 'response_a')

    def test_task_page_returns_a_cursor_for_staff_only(self):
        project = self.project()
        self.s.import_tasks(self.admin, project, {'items': [
            {'external_id': ident, 'prompt': '分页题目 ' + ident, 'response_a': '甲', 'response_b': '乙'}
            for ident in ('P1', 'P2', 'P3')]})
        first = self.s.task_page(self.admin, project, 0, 2)
        self.assertEqual(len(first['items']), 2)
        self.assertEqual(first['next_cursor'], 2)
        second = self.s.task_page(self.admin, project, 2, 2)
        self.assertEqual(len(second['items']), 1)
        self.assertIsNone(second['next_cursor'])
        self.problem(403, self.s.task_page, self.e1, project, 0, 2)

    def test_import_error_report_hides_prompts_and_neutralizes_formulas(self):
        project = self.project()
        secret = 'SECRET-PROMPT-DO-NOT-LEAK'
        lines = []
        for index in range(101):
            lines.append(json.dumps({
                'external_id': '=HYPER' if index == 0 else f'E{index}',
                'prompt': secret, 'response_a': '甲'}, ensure_ascii=False))
        report = self.s.import_error_report(self.admin, project, {'format': 'jsonl', 'content': '\n'.join(lines)})
        self.assertIsInstance(report, dict)
        self.assertIn('csv', report)
        self.assertEqual(report['errors'], 101)
        self.assertIs(report['includes_source_text'], False)
        self.assertIs(report['will_publish'], False)
        self.assertNotIn(secret, report['csv'])
        parsed = list(csv.reader(io.StringIO(report['csv'].lstrip('\ufeff'))))
        hyper = next(cell for row in parsed for cell in row if 'HYPER' in cell)
        self.assertTrue(hyper.startswith("'="))
        self.assertEqual(self.s.project_detail(self.admin, project)['stats']['tasks'], 0)
        self.problem(403, self.s.import_error_report, self.e1, project, {'format': 'jsonl', 'content': '\n'.join(lines)})

    def test_source_group_preview_warns_a_train_row_without_importing_it(self):
        project = self.project()
        self.s.import_tasks(self.admin, project, {'items': [{
            'external_id': 'EV', 'prompt': '评测侧原文', 'response_a': '甲', 'response_b': '乙',
            'split': 'eval', 'source_group': 'family-1'}]})
        preview = self.s.preview_import(self.admin, project, {'format': 'jsonl', 'content': json.dumps({
            'external_id': 'TR', 'prompt': '训练侧另一题', 'response_a': '丙', 'response_b': '丁',
            'split': 'train', 'source_group': 'family-1'}, ensure_ascii=False)})
        row = preview['rows'][0]
        self.assertEqual(row['status'], 'ready')
        self.assertTrue(any('训练导出和 LabelLLM' in message for message in row['messages']))
        self.assertEqual(self.s.project_detail(self.admin, project)['stats']['tasks'], 1)


if __name__ == '__main__':
    unittest.main()

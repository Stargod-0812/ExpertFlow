"""Locks the staff-review holes: budget, freeze bytes, restore, jobs, suspension, adjustments."""
import json
import unittest
from pathlib import Path
import tempfile
from expertflow.security import Problem
from expertflow.service import Service


class StaffRepairTests(unittest.TestCase):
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
        self.finance = self.s.user('finance')
        self.e1 = self.s.user('expert1')
        self.e2 = self.s.user('expert2')

    def tearDown(self):
        self.tmp.cleanup()

    def problem(self, status, fn, *args):
        with self.assertRaises(Problem) as caught:
            fn(*args)
        self.assertEqual(caught.exception.status, status, caught.exception.message)

    def project(self, **config):
        conf = {'redundancy': 1, 'min_seconds': 0, 'budget_cents': 1000, 'reward_cents': 500, **config}
        return self.s.create_project(self.admin, {
            'name': '缝补项目', 'domain': 'general', 'task_type': 'preference', 'config': conf})['id']

    def task(self, project, ident, prompt):
        return self.s.import_tasks(self.admin, project, {'items': [{
            'external_id': ident, 'prompt': prompt, 'response_a': '甲 ' + ident, 'response_b': '乙 ' + ident}]})['task_ids'][0]

    def accept_one(self, project, ident, prompt):
        task = self.task(project, ident, prompt)
        if self.s.project_detail(self.admin, project)['status'] == 'draft':
            self.s.project_status(self.admin, project, {'status': 'active'})
        claimed = self.s.claim(self.e1, task)
        conf = self.s.task_detail(self.e1, task)['config']
        submission = self.s.submit(self.e1, claimed['id'], {
            'label': 'A', 'rationale': '回答甲给出了可核对的约束，足以验收这份劳动。',
            'rubric': {name: 1 for name in conf['criteria']}, 'lease_epoch': claimed['lease_epoch']})['id']
        self.s.review(self.reviewer, submission, {'decision': 'accepted', 'note': '劳动符合约定。'})
        return task

    def test_cancelled_task_releases_budget(self):
        project = self.project(budget_cents=500, reward_cents=500)
        first = self.task(project, 'BUD-1', '第一题占用全部预算')
        self.problem(400, self.task, project, 'BUD-2', '第二题在取消前不应该放下')
        self.s.cancel_task(self.admin, first, {'reason': '这道题还没有劳动，取消并退回预算。'})
        self.assertEqual(self.s.project_detail(self.admin, project)['stats']['reserved_cents'], 0)
        self.task(project, 'BUD-2', '取消后预算应能再导入')

    def test_same_split_exact_duplicate_is_rejected(self):
        project = self.project()
        self.task(project, 'DUP-1', '同一道题')
        self.problem(400, self.s.import_tasks, self.admin, project, {'items': [{
            'external_id': 'DUP-2', 'prompt': '同一道题', 'response_a': '甲 DUP-1', 'response_b': '乙 DUP-1', 'split': 'train'}]})

    def test_restore_returns_adjudication(self):
        project = self.project(redundancy=2, budget_cents=5000)
        task = self.task(project, 'ADJ-1', '需要两份验收才会分歧')
        self.s.project_status(self.admin, project, {'status': 'active'})
        for user, label in ((self.e1, 'A'), (self.e2, 'B')):
            claimed = self.s.claim(user, task)
            conf = self.s.task_detail(user, task)['config']
            submission = self.s.submit(user, claimed['id'], {
                'label': label, 'rationale': f'选择 {label} 是因为证据指向这一侧，且理由足够具体。',
                'rubric': {name: 1 for name in conf['criteria']}, 'lease_epoch': claimed['lease_epoch']})['id']
            self.s.review(self.reviewer, submission, {'decision': 'accepted', 'note': '两份劳动都符合约定。'})
        self.assertEqual(self.s.task_detail(self.admin, task)['status'], 'adjudication')
        self.s.quarantine_task(self.admin, task, {'reason': '先隔离这条分歧，核对样本。'})
        restored = self.s.restore_task(self.admin, task, {'reason': '样本无误，回到裁决。'})
        self.assertEqual(restored['status'], 'adjudication')
        self.assertEqual(self.s.task_detail(self.admin, task)['status'], 'adjudication')

    def test_frozen_body_stays_while_live_export_can_grow(self):
        project = self.project(budget_cents=5000)
        self.accept_one(project, 'FR-1', '第一份可交付样本')
        frozen = self.s.freeze_dataset(self.admin, project, {'note': '只冻这一条'})
        download = self.s.dataset_download(self.admin, frozen['id'])
        self.assertEqual(download['manifest_hash'], frozen['manifest_hash'])
        self.assertEqual(download['body'].count('\n'), 1)
        self.accept_one(project, 'FR-2', '后来才完成的第二条')
        again = self.s.dataset_download(self.admin, frozen['id'])
        self.assertEqual(again['body'], download['body'])
        self.assertGreater(self.s.export_data(self.admin, project, 'jsonl').count('\n'), 1)
        self.s.revoke_dataset(self.admin, frozen['id'], {'reason': '这一版停止分发。'})
        self.problem(409, self.s.dataset_download, self.admin, frozen['id'])

    def test_cancel_during_run_is_not_rewritten_success(self):
        job = self.s.enqueue_job(self.admin, {'kind': 'maintenance.expire', 'payload': {}})

        def cancel_midway(row):
            self.s.job_command(self.admin, row['id'], 'cancel')
            return {'ok': True}

        self.s._execute_job = cancel_midway
        result = self.s.pump_jobs()
        self.assertEqual(result['processed'][0]['status'], 'cancelled')
        self.assertEqual(self.s.jobs(self.admin, job['id'])['status'], 'cancelled')

    def test_suspend_releases_rework_slot(self):
        project = self.project()
        task = self.task(project, 'RW-1', '停用后返工名额应该放开')
        self.s.project_status(self.admin, project, {'status': 'active'})
        claimed = self.s.claim(self.e1, task)
        conf = self.s.task_detail(self.e1, task)['config']
        submission = self.s.submit(self.e1, claimed['id'], {
            'label': 'A', 'rationale': '先交一版，等退回后再停用账号。',
            'rubric': {name: 1 for name in conf['criteria']}, 'lease_epoch': claimed['lease_epoch']})['id']
        self.s.review(self.reviewer, submission, {'decision': 'rejected', 'note': '请补充证据后再交。'})
        self.s.user_status(self.admin, 'expert1', {'status': 'suspended', 'reason': '停止这位专家继续占着返工名额。'})
        taken = self.s.claim(self.e2, task)
        self.assertTrue(taken['id'])

    def test_approved_adjustment_changes_batch_net_not_base(self):
        project = self.project()
        self.accept_one(project, 'PAY-1', '会产生一笔基础应付')
        entry = next(e for e in self.s.ledger(self.admin)['entries'] if e['project_id'] == project)
        base = entry['amount_cents']
        adj = self.s.request_adjustment(self.admin, {
            'ledger_id': entry['id'], 'amount_cents': -100, 'reason': '这笔劳动有重复计酬，申请扣回一百。'})
        self.s.approve_adjustment(self.finance, adj['id'], {'decision': 'approved', 'note': '同意追加一笔负向调整。'})
        fresh = next(e for e in self.s.ledger(self.admin)['entries'] if e['id'] == entry['id'])
        self.assertEqual(fresh['amount_cents'], base)
        self.assertEqual(fresh['net_cents'], base - 100)
        batch = self.s.create_batch(self.finance, {'ledger_ids': [entry['id']]})
        self.assertEqual(batch['total_cents'], base - 100)


if __name__ == '__main__':
    unittest.main()

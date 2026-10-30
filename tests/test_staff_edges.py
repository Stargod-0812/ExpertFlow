"""领取、隔离、释放与最后一个名额上已经存在的行为。"""
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile

from expertflow.security import Problem
from expertflow.service import Service


class StaffEdgeTests(unittest.TestCase):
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
        self.e1 = self.s.user('expert1')
        self.e2 = self.s.user('expert2')

    def tearDown(self):
        self.tmp.cleanup()

    def problem(self, status, fn, *args, **kwargs):
        with self.assertRaises(Problem) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.status, status, caught.exception.message)
        return caught.exception

    def project(self, **config):
        conf = {'redundancy': 1, 'min_seconds': 0, 'budget_cents': 100000, 'reward_cents': 500, **config}
        return self.s.create_project(self.admin, {
            'name': '编制边界项目', 'domain': 'general', 'task_type': 'preference', 'config': conf,
        })['id']

    def task(self, project, ident='STAFF-001'):
        return self.s.import_tasks(self.admin, project, {'items': [{
            'external_id': ident,
            'prompt': '隔离或换租约之后，这份作业还能否提交？ ' + ident,
            'response_a': '服务端按任务状态和租约代数拒绝越权写入。',
            'response_b': '只要拿着原来的租约代数就可以继续提交。',
        }]})['task_ids'][0]

    def publish(self, project):
        self.s.project_status(self.admin, project, {'status': 'active'})

    def answer(self, task, user, epoch, rationale):
        conf = self.s.task_detail(user, task)['config']
        return {
            'label': 'A',
            'rationale': rationale,
            'rubric': {name: 1 for name in conf['criteria']},
            'lease_epoch': epoch,
        }

    def ledger_for(self, assignment_id):
        return [entry for entry in self.s.ledger(self.admin)['entries'] if entry['assignment_id'] == assignment_id]

    def assignment_state(self, assignment_id):
        with self.s.db.transaction() as c:
            return c.execute('SELECT state FROM assignments WHERE id=?', (assignment_id,)).fetchone()[0]

    def submission_count(self, assignment_id):
        with self.s.db.transaction() as c:
            return c.execute('SELECT COUNT(*) FROM submissions WHERE assignment_id=?', (assignment_id,)).fetchone()[0]

    def test_quarantine_rejects_current_epoch_submit_without_ledger(self):
        """领取后隔离，再用当前 lease_epoch 提交，返回 409，且不产生账本。"""
        project = self.project()
        task = self.task(project)
        self.publish(project)
        claim = self.s.claim(self.e1, task)
        self.s.quarantine_task(self.admin, task, {'reason': '样本需要复核，停止继续提交。'})
        err = self.problem(409, self.s.submit, self.e1, claim['id'], self.answer(
            task, self.e1, claim['lease_epoch'], '隔离之后即使租约代数正确，也不应写入提交或应付。'))
        self.assertIn('隔离', err.message)
        self.assertEqual(self.assignment_state(claim['id']), 'claimed')
        self.assertEqual(self.submission_count(claim['id']), 0)
        self.assertEqual(self.ledger_for(claim['id']), [])

    def test_quarantine_draft_saves_but_submit_stays_unsubmitted(self):
        """隔离仍允许保存草稿。草稿可以保存，但提交被拒绝，作业不会变成已提交。"""
        project = self.project()
        task = self.task(project, 'STAFF-DRAFT')
        self.publish(project)
        claim = self.s.claim(self.e1, task)
        self.s.quarantine_task(self.admin, task, {'reason': '隔离期间核对草稿是否还能落库。'})
        saved = self.s.draft(self.e1, claim['id'], {
            'label': 'A',
            'rationale': '隔离期间先把判断留在草稿里。',
            'lease_epoch': claim['lease_epoch'],
        })
        self.assertIsInstance(saved['saved_at'], float)
        detail = self.s.task_detail(self.e1, task)
        self.assertEqual(detail['assignment']['state'], 'claimed')
        self.assertEqual(detail['assignment']['draft']['label'], 'A')
        self.assertEqual(detail['assignment']['draft']['rationale'], '隔离期间先把判断留在草稿里。')
        err = self.problem(409, self.s.submit, self.e1, claim['id'], self.answer(
            task, self.e1, claim['lease_epoch'], '隔离期间保存过草稿，仍然不能把作业提交出去。'))
        self.assertIn('隔离', err.message)
        after = self.s.task_detail(self.e1, task)
        self.assertEqual(after['assignment']['state'], 'claimed')
        self.assertNotEqual(after['assignment']['state'], 'submitted')
        self.assertEqual(after['assignment']['draft']['rationale'], '隔离期间先把判断留在草稿里。')
        self.assertEqual(self.submission_count(claim['id']), 0)
        self.assertEqual(self.ledger_for(claim['id']), [])

    def test_release_then_reclaim_rejects_old_epoch_and_accepts_new(self):
        """释放后重新领取：旧 lease_epoch 提交返回 409，新 epoch 可以提交。"""
        project = self.project()
        task = self.task(project, 'STAFF-EPOCH')
        self.publish(project)
        claim = self.s.claim(self.e1, task)
        old_epoch = claim['lease_epoch']
        self.s.release(self.e1, claim['id'])
        again = self.s.claim(self.e1, task)
        self.assertEqual(again['id'], claim['id'])
        self.assertFalse(again['existing'])
        self.assertGreater(again['lease_epoch'], old_epoch)
        err = self.problem(409, self.s.submit, self.e1, claim['id'], self.answer(
            task, self.e1, old_epoch, '旧租约在重新领取之后不能再提交。'))
        self.assertIn('租约', err.message)
        self.assertEqual(self.assignment_state(claim['id']), 'claimed')
        self.assertEqual(self.submission_count(claim['id']), 0)
        done = self.s.submit(self.e1, again['id'], self.answer(
            task, self.e1, again['lease_epoch'], '新租约代数与当前作业一致，可以提交这份判断。'))
        self.assertEqual(done['status'], 'pending')
        self.assertEqual(done['revision'], 1)
        self.assertEqual(self.assignment_state(claim['id']), 'submitted')
        self.assertEqual(self.submission_count(claim['id']), 1)

    def test_two_experts_only_one_takes_the_last_slot(self):
        """redundancy 为 1 时，两个专家并发领取最后一个名额，只有一个成功。"""
        project = self.project(redundancy=1)
        task = self.task(project, 'STAFF-RACE')
        self.publish(project)

        def claim(user):
            try:
                return self.s.claim(user, task)
            except Problem as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, [self.e1, self.e2]))
        won = [item for item in results if isinstance(item, dict)]
        denied = [item for item in results if isinstance(item, Problem)]
        self.assertEqual(len(won), 1, results)
        self.assertEqual(len(denied), 1, results)
        self.assertEqual(denied[0].status, 409)
        self.assertIn('名额', denied[0].message)
        self.assertFalse(won[0]['existing'])
        with self.s.db.transaction() as c:
            held = list(c.execute(
                "SELECT id, user_id, state FROM assignments WHERE task_id=? AND state NOT IN ('released','expired')",
                (task,)))
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0]['id'], won[0]['id'])
        self.assertEqual(held[0]['state'], 'claimed')
        self.assertIn(held[0]['user_id'], ('expert1', 'expert2'))


if __name__ == '__main__':
    unittest.main()

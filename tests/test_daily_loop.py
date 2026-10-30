"""Daily-loop invariants: appeals hold net, drafts survive, diffs do not rewrite tasks."""
import csv
import io
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from expertflow.security import Problem
from expertflow.service import Service, _csv_cell, _redact


class DailyLoopTests(unittest.TestCase):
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
        return caught.exception

    def project(self, **config):
        conf = {'redundancy': 1, 'min_seconds': 0, 'budget_cents': 5000, 'reward_cents': 500, **config}
        return self.s.create_project(self.admin, {
            'name': '每日闭环', 'domain': 'general', 'task_type': 'preference', 'config': conf})['id']

    def task(self, project, ident, prompt, split='train'):
        return self.s.import_tasks(self.admin, project, {'items': [{
            'external_id': ident, 'prompt': prompt, 'response_a': '甲 ' + ident,
            'response_b': '乙 ' + ident, 'split': split}]})['task_ids'][0]

    def publish(self, project):
        if self.s.project_detail(self.admin, project)['status'] == 'draft':
            self.s.project_status(self.admin, project, {'status': 'active'})

    def claim(self, project, ident, prompt, user=None, split='train'):
        user = user or self.e1
        task = self.task(project, ident, prompt, split)
        self.publish(project)
        claimed = self.s.claim(user, task)
        detail = self.s.task_detail(user, task)
        return task, claimed, detail['config']

    def body(self, config, label='A', rationale='回答甲给出了可核对的约束，足以说明这份判断。', epoch=None):
        payload = {'label': label, 'rationale': rationale, 'rubric': {name: 1 for name in config['criteria']}}
        if epoch is not None:
            payload['lease_epoch'] = epoch
        return payload

    def accept(self, project, ident, prompt, split='train'):
        task, claimed, config = self.claim(project, ident, prompt, split=split)
        submission = self.s.submit(self.e1, claimed['id'], self.body(config, epoch=claimed['lease_epoch']))['id']
        self.s.review(self.reviewer, submission, {'decision': 'accepted', 'note': '劳动符合约定。'})
        return task, claimed

    def net(self, user, ledger_id):
        rows = self.s.ledger(user)['entries']
        return next(row['net_cents'] for row in rows if row['id'] == ledger_id)

    def test_adjustment_appeal_holds_net_until_an_independent_decision(self):
        project = self.project()
        self.accept(project, 'PAY-1', '申诉期间净额应回到原应付')
        entry = self.s.ledger(self.e1)['entries'][0]
        base = entry['amount_cents']
        pending = self.s.request_adjustment(self.admin, {
            'ledger_id': entry['id'], 'amount_cents': -100, 'reason': '先申请一笔尚未批准的扣减。'})
        self.problem(409, self.s.appeal_adjustment, self.e1, pending['id'], {'reason': '还没批准的调整不能申诉。'})
        approved = self.s.request_adjustment(self.admin, {
            'ledger_id': entry['id'], 'amount_cents': -100, 'reason': '这笔扣减需要专家可以申诉。'})
        self.s.approve_adjustment(self.finance, approved['id'], {'decision': 'approved', 'note': '已核对扣减依据。'})
        self.assertEqual(self.net(self.e1, entry['id']), base - 100)
        self.assertEqual(self.s.ledger(self.admin)['entries'][0]['amount_cents'], base)
        self.problem(403, self.s.appeal_adjustment, self.e2, approved['id'], {'reason': '不能申诉别人的报酬调整。'})
        held = self.s.appeal_adjustment(self.e1, approved['id'], {'reason': '这笔扣减没有对应的劳动问题说明。'})
        self.assertFalse(held['counts_in_net'])
        self.assertEqual(self.net(self.e1, entry['id']), base)
        self.problem(409, self.s.create_batch, self.admin, {'ledger_ids': [entry['id']]})
        self.problem(403, self.s.resolve_adjustment_appeal, self.admin, approved['id'], {'decision': 'upheld', 'note': '申请人不能自己维持。'})
        self.problem(403, self.s.resolve_adjustment_appeal, self.finance, approved['id'], {'decision': 'upheld', 'note': '结算角色不能关闭申诉。'})
        self.problem(403, self.s.resolve_adjustment_appeal, self.e1, approved['id'], {'decision': 'overturned', 'note': '专家不能给自己改判。'})
        upheld = self.s.resolve_adjustment_appeal(self.reviewer, approved['id'], {'decision': 'upheld', 'note': '扣减依据仍然成立。'})
        self.assertEqual(upheld['status'], 'approved')
        self.assertEqual(self.net(self.e1, entry['id']), base - 100)
        self.assertEqual(self.s.ledger(self.admin)['entries'][0]['amount_cents'], base)

    def test_overturned_adjustment_stays_out_of_the_batch(self):
        project = self.project()
        self.accept(project, 'PAY-2', '撤销后的调整不能进批次净额')
        entry = self.s.ledger(self.e1)['entries'][0]
        base = entry['amount_cents']
        approved = self.s.request_adjustment(self.admin, {
            'ledger_id': entry['id'], 'amount_cents': -100, 'reason': '另一笔扣减会被独立复核撤销。'})
        self.s.approve_adjustment(self.finance, approved['id'], {'decision': 'approved', 'note': '先批准再接受申诉。'})
        self.s.appeal_adjustment(self.e1, approved['id'], {'reason': '扣减和这份作业的验收结论矛盾。'})
        overturned = self.s.resolve_adjustment_appeal(self.reviewer, approved['id'], {'decision': 'overturned', 'note': '扣减不成立。'})
        self.assertEqual(overturned['status'], 'overturned')
        self.assertEqual(self.net(self.e1, entry['id']), base)
        batch = self.s.create_batch(self.admin, {'ledger_ids': [entry['id']]})
        self.assertEqual(batch['total_cents'], base)

    def test_renew_is_once_and_expiry_keeps_the_draft(self):
        project = self.project(lease_minutes=30)
        task, claimed, config = self.claim(project, 'LEASE-1', '延长一次之后不能再延长')
        self.s.draft(self.e1, claimed['id'], self.body(config, epoch=claimed['lease_epoch'], rationale='这份草稿在到期后也必须还在。'))
        renewed = self.s.renew_lease(self.e1, claimed['id'])
        self.assertTrue(renewed['renewed'])
        self.assertGreater(renewed['expires_at'], time.time())
        self.assertEqual(self.s.task_detail(self.e1, task)['assignment']['lease_epoch'], claimed['lease_epoch'])
        self.problem(409, self.s.renew_lease, self.e1, claimed['id'])
        with self.s.db.transaction(True) as cursor:
            cursor.execute('UPDATE assignments SET expires_at=? WHERE id=?', (time.time() - 5, claimed['id']))
        self.problem(409, self.s.renew_lease, self.e1, claimed['id'])
        history = self.s.draft_history(self.e1, claimed['id'])
        self.assertEqual(history['state'], 'expired')
        self.assertEqual(history['draft']['rationale'], '这份草稿在到期后也必须还在。')

    def test_recover_uses_a_new_epoch_and_the_frozen_price(self):
        project = self.project()
        task, claimed, config = self.claim(project, 'REC-1', '释放后的原稿要显式恢复')
        old_epoch = claimed['lease_epoch']
        reward = self.s.task_detail(self.e1, task)['assignment']['reward_cents']
        self.s.draft(self.e1, claimed['id'], self.body(config, epoch=old_epoch, rationale='释放之后仍应能放回这份理由。'))
        self.s.release(self.e1, claimed['id'])
        self.s.update_config(self.admin, project, {'expected_version': 1, 'config': {**config, 'reward_cents': 900}})
        self.problem(400, self.s.recover_assignment, self.e1, claimed['id'], {'accept_terms': 'true'})
        recovered = self.s.recover_assignment(self.e1, claimed['id'], {'accept_terms': True})
        self.assertNotEqual(recovered['lease_epoch'], old_epoch)
        self.assertEqual(recovered['reward_cents'], reward)
        self.assertTrue(recovered['price_unchanged'])
        detail = self.s.task_detail(self.e1, task)
        self.assertEqual(detail['assignment']['draft']['rationale'], '释放之后仍应能放回这份理由。')
        self.assertEqual(detail['assignment']['reward_cents'], reward)
        self.problem(409, self.s.submit, self.e1, claimed['id'], self.body(config, epoch=old_epoch))
        submitted = self.s.submit(self.e1, claimed['id'], self.body(config, epoch=recovered['lease_epoch']))
        self.assertEqual(submitted['status'], 'pending')

    def test_recover_does_not_take_a_slot_held_by_someone_else(self):
        project = self.project()
        task, claimed, config = self.claim(project, 'REC-2', '名额被别人持有时不能恢复')
        self.s.draft(self.e1, claimed['id'], self.body(config, epoch=claimed['lease_epoch'], rationale='这份原稿不该写进别人的作业。'))
        self.s.release(self.e1, claimed['id'])
        self.s.claim(self.e2, task)
        self.problem(409, self.s.recover_assignment, self.e1, claimed['id'], {'accept_terms': True})
        self.assertEqual(self.s.task_detail(self.e2, task)['assignment']['draft'], {})
        self.assertEqual(self.s.draft_history(self.e1, claimed['id'])['state'], 'released')

    def test_withdraw_lets_the_expert_submit_a_revision(self):
        project = self.project()
        task, claimed, config = self.claim(project, 'APL-1', '撤回申诉后可以继续修订')
        submission = self.s.submit(self.e1, claimed['id'], self.body(config, epoch=claimed['lease_epoch']))['id']
        self.s.review(self.reviewer, submission, {'decision': 'rejected', 'note': '请补充证据后再交。'})
        appeal = self.s.appeal(self.e1, submission, {'reason': '退回理由没有指出具体错误。'})
        self.problem(409, self.s.submit, self.e1, claimed['id'], self.body(config, epoch=claimed['lease_epoch'], rationale='申诉还开着时不能交修订。'))
        self.problem(403, self.s.withdraw_appeal, self.e2, appeal['id'])
        withdrawn = self.s.withdraw_appeal(self.e1, appeal['id'])
        self.assertEqual(withdrawn['status'], 'withdrawn')
        self.problem(409, self.s.withdraw_appeal, self.e1, appeal['id'])
        revised = self.s.submit(self.e1, claimed['id'], self.body(config, epoch=claimed['lease_epoch'], rationale='撤回之后补上了可核对的证据。'))
        self.assertEqual(revised['revision'], 2)

    def test_clone_is_an_empty_draft(self):
        project = self.project()
        self.task(project, 'CLN-1', '原项目有题，副本不能带着走')
        cloned = self.s.clone_project(self.admin, project)
        detail = self.s.project_detail(self.admin, cloned['id'])
        self.assertEqual(cloned['status'], 'draft')
        self.assertEqual(cloned['copied_tasks'], 0)
        self.assertEqual(detail['stats']['tasks'], 0)
        self.assertTrue(detail['name'].endswith('副本'))
        self.problem(403, self.s.clone_project, self.e1, project)

    def test_rules_diff_names_the_clause_and_leaves_old_tasks(self):
        project = self.project()
        task = self.task(project, 'RUL-1', '已经导入的单价不能被差异比较改写')
        before = self.s.task_detail(self.admin, task)['config']['reward_cents']
        self.publish(project)
        claimed = self.s.claim(self.e1, task)
        config = self.s.task_detail(self.e1, task)['config']
        self.s.update_config(self.admin, project, {'expected_version': 1, 'config': {**config, 'reward_cents': 800}})
        diff = self.s.rules_diff(self.e1, project, '1', 2)
        changed = {item['field']: item for item in diff['changes']}
        self.assertEqual(changed['reward_cents']['before'], before)
        self.assertEqual(changed['reward_cents']['after'], 800)
        self.assertIn('作业指引', diff['unchanged'])
        self.assertEqual(self.s.task_detail(self.admin, task)['config']['reward_cents'], before)
        self.problem(403, self.s.rules_diff, self.e2, project, 1, 2)
        self.problem(403, self.s.rules_diff, self.finance, project, 1, 2)
        self.assertEqual(claimed['lease_epoch'], self.s.task_detail(self.e1, task)['assignment']['lease_epoch'])

    def test_import_sample_and_cancel_do_not_touch_tasks(self):
        project = self.project()
        self.task(project, 'IMP-1', '取消导入不能删掉这一题')
        before = self.s.project_detail(self.admin, project)['stats']['tasks']
        sample = self.s.import_sample(self.admin, project)
        self.assertEqual(sample['written'], 0)
        self.assertIn('SAMPLE-1', sample['content'])
        cancelled = self.s.import_cancel(self.admin, project)
        self.assertEqual(cancelled['written'], 0)
        self.assertFalse(cancelled['published'])
        self.assertEqual(cancelled['tasks'], before)
        self.assertEqual(self.s.project_detail(self.admin, project)['stats']['tasks'], before)

    def test_earnings_export_is_only_the_callers_rows(self):
        project = self.project()
        self.accept(project, 'EAR-1', '导出不能看到别人的应付')
        entry = self.s.ledger(self.e1)['entries'][0]
        with self.s.db.transaction(True) as cursor:
            cursor.execute("UPDATE projects SET name=? WHERE id=?", ('=坏项目', project))
        exported = self.s.ledger_export(self.e1)
        rows = list(csv.reader(io.StringIO(exported['body'].lstrip('\ufeff'))))
        self.assertEqual(rows[0][0], 'ledger_id')
        own = next(row for row in rows[1:] if row[0] == entry['id'])
        self.assertTrue(own[1].startswith("'="))
        admin_export = self.s.ledger_export(self.admin)
        self.assertEqual(admin_export['rows'], 0)
        self.assertNotIn(entry['id'], admin_export['body'])
        self.problem(404, self.s.ledger_detail, self.e2, entry['id'])
        own = self.s.ledger_detail(self.e1, entry['id'])
        self.assertEqual(own['net_cents'], entry['amount_cents'])
        self.assertIsNone(own['batch'])
        self.assertNotIn('external_ref', own)

    def test_failed_eval_becomes_feedback_not_a_training_task(self):
        project = self.project()
        prompt = '这条 eval 原题不应该出现在反馈或新任务里。'
        self.accept(project, 'EV-1', prompt, split='eval')
        before = self.s.project_detail(self.admin, project)['stats']['tasks']
        experiment = self.s.create_experiment(self.admin, {
            'name': '失败对照', 'project_id': project,
            'predictions': [{'model': 'candidate', 'external_id': 'EV-1', 'label': 'B'}]})
        created = self.s.eval_to_feedback(self.admin, {
            'experiment_id': experiment['id'], 'model': 'candidate', 'external_id': 'EV-1',
            'label': 'B', 'note': '覆盖率不是准确率。'})
        self.assertFalse(created['training_task_created'])
        self.assertFalse(created['copied_prompt'])
        self.assertEqual(created['tasks_after'], before)
        feedback = next(item for item in self.s.feedback(self.admin) if item['id'] == created['id'])
        self.assertNotIn(prompt, feedback['content'])
        self.assertIn('EV-1', feedback['content'])
        self.problem(409, self.s.eval_to_feedback, self.admin, {
            'experiment_id': experiment['id'], 'model': 'candidate', 'external_id': 'EV-1',
            'label': 'A', 'note': '预测正确时不能当成失败。'})
        self.task(project, 'TR-1', '训练集编号不能拿去当失败样本')
        self.problem(409, self.s.eval_to_feedback, self.admin, {
            'experiment_id': experiment['id'], 'model': 'candidate', 'external_id': 'TR-1',
            'label': 'B', 'note': '训练题不能混进来。'})
        self.problem(403, self.s.eval_to_feedback, self.e1, {
            'experiment_id': experiment['id'], 'model': 'candidate', 'external_id': 'EV-1',
            'label': 'B', 'note': '专家不能从这里取评测。'})

    def test_incomparable_eval_scores_are_not_subtracted(self):
        project = self.project()
        self.accept(project, 'EV-2', '第一份真值', split='eval')
        first = self.s.create_experiment(self.admin, {
            'name': '实验甲', 'project_id': project,
            'predictions': [{'model': 'candidate', 'external_id': 'EV-2', 'label': 'A'}]})
        second = self.s.create_experiment(self.admin, {
            'name': '实验乙', 'project_id': project,
            'predictions': [{'model': 'candidate', 'external_id': 'EV-2', 'label': 'B'}]})
        same = self.s.compare_experiments(self.admin, {'left_id': second['id'], 'right_id': first['id']})
        self.assertTrue(same['comparable'])
        self.assertEqual(same['accuracy_delta']['candidate'], -1)
        self.accept(project, 'EV-3', '后来才完成的第二条 eval', split='eval')
        third = self.s.create_experiment(self.admin, {
            'name': '实验丙', 'project_id': project,
            'predictions': [
                {'model': 'candidate', 'external_id': 'EV-2', 'label': 'A'},
                {'model': 'candidate', 'external_id': 'EV-3', 'label': 'A'}]})
        different = self.s.compare_experiments(self.admin, {'left_id': third['id'], 'right_id': first['id']})
        self.assertFalse(different['comparable'])
        self.assertIsNone(different['accuracy_delta'])
        self.assertIn('不能把两个准确率相减', different['reason'])

    def test_dispute_blocks_new_receipts_until_someone_else_reconciles(self):
        project = self.project()
        self.accept(project, 'PAY-3', '核查不能把批次写成已付清')
        entry = self.s.ledger(self.e1)['entries'][0]
        batch = self.s.create_batch(self.admin, {'ledger_ids': [entry['id']]})
        self.s.dispute_batch(self.finance, batch['id'], {'reason': '凭证金额和批次对不上。'})
        self.problem(409, self.s.confirm_batch, self.admin, batch['id'], {
            'external_ref': 'SHOULD-NOT-LAND', 'confirmation': '已核验外部付款凭证'})
        self.problem(403, self.s.reconcile_batch, self.finance, batch['id'], {'note': '同一个人不能自己关闭核查。'})
        reconciled = self.s.reconcile_batch(self.admin, batch['id'], {'note': '金额已核对，恢复登记。'})
        self.assertEqual(reconciled['status'], 'prepared')
        self.assertFalse(reconciled['fully_confirmed'])
        self.assertTrue(reconciled['no_transfer_executed'])
        confirmed = self.s.confirm_batch(self.finance, batch['id'], {
            'external_ref': 'MOCK-RECEIPT-9', 'confirmation': '已核验外部付款凭证'})
        self.assertTrue(confirmed['no_transfer_executed'])
        detail = self.s.ledger_detail(self.e1, entry['id'])
        self.assertNotIn('external_ref', detail['batch'])
        admin_detail = self.s.ledger_detail(self.admin, entry['id'])
        self.assertEqual(admin_detail['batch']['external_ref'], 'MOCK-RECEIPT-9')

    def test_reopen_keeps_the_previous_response(self):
        created = self.s.feedback(self.e1, {'category': 'bug', 'content': '提交后页面没有回到作业列表。'})
        self.s.feedback(self.admin, {'status': 'resolved', 'response': '已经处理过一次。'}, created['id'])
        reopened = self.s.reopen_feedback(self.admin, created['id'], {'note': '同样的问题又出现了。'})
        self.assertTrue(reopened['previous_response_kept'])
        row = next(item for item in self.s.feedback(self.admin) if item['id'] == created['id'])
        self.assertEqual(row['status'], 'open')
        self.assertIn('已经处理过一次', row['response'])
        self.assertIn('同样的问题又出现了', row['response'])
        self.problem(409, self.s.reopen_feedback, self.admin, created['id'], {'note': '打开中的问题不能再打开。'})
        self.problem(403, self.s.reopen_feedback, self.reviewer, created['id'], {'note': '别人的问题不能重开。'})

    def test_audit_export_records_itself_and_neutralizes_formulas(self):
        self.assertEqual(_csv_cell('=1+1'), "'=1+1")
        self.assertEqual(_redact({'password': 'secret', 'reason': 'ok'})['password'], '[redacted]')
        with self.s.db.transaction(True) as cursor:
            cursor.execute("UPDATE users SET name=? WHERE id='admin'", ('=cmd',))
        body = self.s.audit_export(self.admin)
        rows = list(csv.reader(io.StringIO(body.lstrip('\ufeff'))))
        self.assertEqual(rows[0], ['id', 'time', 'actor', 'action', 'entity', 'details'])
        self.assertTrue(any(row[3] == 'audit.exported' for row in rows[1:]))
        for row in rows[1:]:
            for cell in row:
                self.assertNotIn(cell[:1], '=+-@', cell)
        self.problem(403, self.s.audit_export, self.e1)

    def test_restore_validate_does_not_replace_the_live_database(self):
        project = self.project()
        folder = self.path / 'backups'
        folder.mkdir()
        self.s.db.backup(folder / 'manual-test.sqlite3')
        before = self.s.project_detail(self.admin, project)['name']
        report = self.s.restore_validate(self.admin, {'filename': 'manual-test.sqlite3'})
        self.assertFalse(report['applied'])
        self.assertFalse(report['will_overwrite'])
        self.assertTrue(report['audit']['valid'])
        self.assertEqual(self.s.project_detail(self.admin, project)['name'], before)
        listed = self.s.list_backups(self.admin)
        self.assertIn('manual-test.sqlite3', [item['name'] for item in listed['items']])
        self.problem(400, self.s.restore_validate, self.admin, {'filename': '../expertflow.sqlite3'})
        self.problem(403, self.s.restore_validate, self.e1, {'filename': 'manual-test.sqlite3'})
        with sqlite3.connect(folder / 'manual-test.sqlite3') as broken:
            broken.execute("UPDATE audit SET hash=? WHERE id=(SELECT MAX(id) FROM audit)", ('0' * 64,))
        tampered = self.s.restore_validate(self.admin, {'filename': 'manual-test.sqlite3'})
        self.assertFalse(tampered['audit']['valid'])
        self.assertFalse(tampered['applied'])
        self.assertEqual(self.s.project_detail(self.admin, project)['name'], before)


if __name__ == '__main__':
    unittest.main()

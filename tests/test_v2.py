"""ExpertFlow 2.0 invariants that the 1.0 suite did not lock down."""
import json, time, unittest
from pathlib import Path
import tempfile
from expertflow.security import Problem
from expertflow.service import Service


class V2Tests(unittest.TestCase):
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

    def problem(self, status, fn, *args, **kwargs):
        with self.assertRaises(Problem) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.status, status, caught.exception.message)

    def project(self, **config):
        conf = {'redundancy': 1, 'min_seconds': 0, 'budget_cents': 100000, 'reward_cents': 500, **config}
        return self.s.create_project(self.admin, {'name': '二代验收项目', 'domain': 'general', 'task_type': 'preference', 'config': conf})['id']

    def task(self, project, ident='V2-001'):
        return self.s.import_tasks(self.admin, project, {'items': [{
            'external_id': ident, 'prompt': '怎样保留到期草稿？ ' + ident,
            'response_a': '到期只释放作业权，原稿留在服务端。', 'response_b': '到期时清空草稿。',
        }]})['task_ids'][0]

    def test_expiry_keeps_draft_and_old_epoch_cannot_write(self):
        project = self.project()
        task = self.task(project)
        self.s.project_status(self.admin, project, {'status': 'active'})
        claim = self.s.claim(self.e1, task)
        self.s.draft(self.e1, claim['id'], {'label': 'A', 'rationale': '尚未写完但必须保留的草稿', 'lease_epoch': claim['lease_epoch']})
        with self.s.db.transaction(True) as c:
            c.execute('UPDATE assignments SET expires_at=? WHERE id=?', (time.time() - 5, claim['id']))
        self.problem(409, self.s.draft, self.e1, claim['id'], {'label': 'B', 'rationale': '过期后不能改'})
        with self.s.db.transaction() as c:
            draft = json.loads(c.execute('SELECT draft FROM assignments WHERE id=?', (claim['id'],)).fetchone()[0])
            state = c.execute('SELECT state FROM assignments WHERE id=?', (claim['id'],)).fetchone()[0]
        self.assertEqual(state, 'expired')
        self.assertEqual(draft['rationale'], '尚未写完但必须保留的草稿')
        history = self.s.draft_history(self.e1, claim['id'])
        self.assertTrue(history['archive'])
        again = self.s.claim(self.e1, task)
        self.assertEqual(again['id'], claim['id'])
        self.assertGreater(again['lease_epoch'], claim['lease_epoch'])
        detail = self.s.task_detail(self.e1, task)
        self.assertEqual(detail['assignment']['draft']['label'], 'A')
        self.problem(409, self.s.submit, self.e1, claim['id'], {
            'label': 'A', 'rationale': '用旧租约提交不应该成功，服务端必须拒绝。',
            'rubric': {'事实准确': 1, '遵循任务': 1, '理由充分': 1}, 'lease_epoch': claim['lease_epoch']})
        self.problem(409, self.s.submit, self.e1, claim['id'], {
            'label': 'A', 'rationale': '不带租约代数也不应该写进新租约。',
            'rubric': {'事实准确': 1, '遵循任务': 1, '理由充分': 1}})

    def test_partial_payment_is_not_fully_confirmed(self):
        entries = [e for e in self.s.ledger(self.admin)['entries'] if e['status'] == 'payable']
        self.assertGreaterEqual(len(entries), 1)
        target = entries[0]
        batch = self.s.create_batch(self.admin, {'ledger_ids': [target['id']]})
        first = self.s.confirm_batch(self.finance, batch['id'], {
            'external_ref': 'PART-0001', 'confirmation': '已核验外部付款凭证', 'amount_cents': 1})
        self.assertEqual(first['status'], 'partially_confirmed')
        self.assertFalse(first['fully_confirmed'])
        self.assertGreater(first['remaining_cents'], 0)
        row = next(e for e in self.s.ledger(self.admin)['entries'] if e['id'] == target['id'])
        self.assertEqual(row['status'], 'partially_confirmed')
        self.assertNotEqual(row['status'], 'externally_paid')
        self.problem(403, self.s.confirm_batch, self.admin, batch['id'], {
            'external_ref': 'PART-0002', 'confirmation': '已核验外部付款凭证', 'amount_cents': first['remaining_cents']})
        done = self.s.confirm_batch(self.finance, batch['id'], {
            'external_ref': 'PART-0002', 'confirmation': '已核验外部付款凭证', 'amount_cents': first['remaining_cents']})
        self.assertEqual(done['status'], 'externally_paid')
        self.assertEqual(done['remaining_cents'], 0)
        replay = self.s.confirm_batch(self.finance, batch['id'], {
            'external_ref': 'PART-0002', 'confirmation': '已核验外部付款凭证', 'amount_cents': 1})
        self.assertTrue(replay['idempotent'])

    def test_adjustment_requires_second_person_and_keeps_base_entry(self):
        entry = next(e for e in self.s.ledger(self.admin)['entries'] if e['status'] == 'payable')
        before = entry['amount_cents']
        adj = self.s.request_adjustment(self.admin, {'ledger_id': entry['id'], 'amount_cents': -100, 'reason': '重复劳动的更正申请，需要另一人审批。'})
        self.problem(403, self.s.approve_adjustment, self.admin, adj['id'], {'decision': 'approved', 'note': '申请人不能自批。'})
        result = self.s.approve_adjustment(self.finance, adj['id'], {'decision': 'approved', 'note': '已核对，同意追加调整分录。'})
        self.assertTrue(result['base_ledger_unchanged'])
        after = next(e for e in self.s.ledger(self.admin)['entries'] if e['id'] == entry['id'])
        self.assertEqual(after['amount_cents'], before)

    def test_idempotency_key_replays_same_body(self):
        payload = {'kind': 'maintenance.expire', 'payload': {}}
        key = 'idem-key-0001'
        self.assertIsNone(self.s.read_receipt(self.admin, key, payload))
        first = self.s.enqueue_job(self.admin, payload)
        self.s.save_receipt(self.admin, key, payload, first)
        self.assertEqual(self.s.read_receipt(self.admin, key, payload)['id'], first['id'])
        self.problem(409, self.s.read_receipt, self.admin, key, {'kind': 'dataset.freeze', 'payload': {}})

    def test_job_survives_new_process_and_can_be_cancelled(self):
        job = self.s.enqueue_job(self.admin, {'kind': 'maintenance.expire', 'payload': {}})
        restarted = Service(self.path)
        found = restarted.jobs(self.admin, job['id'])
        self.assertEqual(found['status'], 'queued')
        restarted.job_command(self.admin, job['id'], 'cancel')
        pumped = restarted.pump_jobs()
        self.assertFalse(any(item['id'] == job['id'] and item['status'] == 'succeeded' for item in pumped['processed']))
        self.assertEqual(restarted.jobs(self.admin, job['id'])['status'], 'cancelled')
        other = restarted.enqueue_job(self.admin, {'kind': 'maintenance.expire', 'payload': {}})
        restarted.pump_jobs()
        self.assertEqual(restarted.jobs(self.admin, other['id'])['status'], 'succeeded')

    def test_import_preview_does_not_publish_rows(self):
        project = self.project()
        preview = self.s.preview_import(self.admin, project, {'format': 'jsonl', 'content': '\n'.join([
            json.dumps({'external_id': 'MAP-1', 'prompt': '题目', 'response_a': '甲', 'response_b': '乙'}),
            json.dumps({'external_id': 'MAP-2', 'prompt': ''}),
        ])})
        self.assertFalse(preview['will_publish'])
        self.assertEqual(preview['summary']['errors'], 1)
        self.assertEqual(self.s.project_detail(self.admin, project)['stats']['tasks'], 0)
        mapped = self.s.preview_import(self.admin, project, {
            'format': 'csv',
            'mapping': {'external_id': '编号', 'prompt': '问题', 'response_a': '甲', 'response_b': '乙'},
            'content': '编号,问题,甲,乙\nM-1,映射后的题目,回答甲,回答乙\n'})
        self.assertEqual(mapped['summary']['ready'], 1)
        self.assertEqual(mapped['rows'][0]['external_id'], 'M-1')
        committed = self.s.import_tasks(self.admin, project, {
            'format': 'csv',
            'mapping': {'external_id': '编号', 'prompt': '问题', 'response_a': '甲', 'response_b': '乙'},
            'content': '编号,问题,甲,乙\nM-9,映射后的题目,回答甲,回答乙\n'})
        self.assertEqual(committed['created'], 1)
        self.assertEqual(self.s.project_detail(self.admin, project)['stats']['tasks'], 1)

    def test_adjustment_list_is_scoped_to_finance_roles(self):
        self.assertEqual(self.s.list_adjustments(self.finance)['items'], [])
        self.problem(403, self.s.list_adjustments, self.e1)

    def test_dataset_freeze_excludes_gold_and_can_be_revoked_without_rewrite(self):
        project = self.project()
        train = self.task(project, 'TRAIN-1')
        self.s.import_tasks(self.admin, project, {'items': [{
            'external_id': 'GOLD-1', 'prompt': '标准题不应进入交付集', 'response_a': '甲', 'response_b': '乙', 'gold_label': 'A'}]})
        self.s.project_status(self.admin, project, {'status': 'active'})
        claimed = self.s.claim(self.e1, train)
        conf = self.s.task_detail(self.e1, train)['config']
        submission = self.s.submit(self.e1, claimed['id'], {
            'label': 'A', 'rationale': '回答甲说明了到期后原稿仍保留，符合交付要求。',
            'rubric': {name: 1 for name in conf['criteria']}, 'lease_epoch': claimed['lease_epoch']})['id']
        self.s.review(self.reviewer, submission, {'decision': 'accepted', 'note': '证据足够，予以验收。'})
        frozen = self.s.freeze_dataset(self.admin, project, {'note': '第一版交付'})
        self.assertEqual(frozen['status'], 'frozen')
        self.assertEqual(frozen['item_count'], 1)
        body = self.s.export_data(self.admin, project, 'jsonl')
        self.assertNotIn('GOLD-1', body)
        self.assertNotIn('gold_label', body)
        revoked = self.s.revoke_dataset(self.admin, frozen['id'], {'reason': '发现切分问题，停止继续分发。'})
        self.assertEqual(revoked['manifest_hash'], frozen['manifest_hash'])
        self.assertEqual(self.s.datasets(self.admin, project)[0]['status'], 'revoked')

    def test_quarantine_blocks_claim_and_cancel_refuses_started_work(self):
        project = self.project()
        task = self.task(project)
        self.s.project_status(self.admin, project, {'status': 'active'})
        self.s.quarantine_task(self.admin, task, {'reason': '样本疑似泄漏，先隔离。'})
        self.problem(409, self.s.claim, self.e1, task)
        self.s.restore_task(self.admin, task, {'reason': '复核后恢复领取。'})
        claimed = self.s.claim(self.e1, task)
        self.problem(409, self.s.cancel_task, self.admin, task, {'reason': '已经有人领取，不能当作未开始取消。'})
        self.s.quarantine_task(self.admin, task, {'reason': '领取之后发现样本问题，停止继续提交。'})
        conf = self.s.task_detail(self.e1, task)['config']
        self.problem(409, self.s.submit, self.e1, claimed['id'], {
            'label': 'A', 'rationale': '隔离之后不应该还能提交这份作业。',
            'rubric': {name: 1 for name in conf['criteria']}, 'lease_epoch': claimed['lease_epoch']})

    def test_password_reset_does_not_send_mail_or_reveal_account(self):
        result = self.s.request_password_reset({'email': 'missing@example.test'})
        self.assertFalse(result['delivered'])
        self.assertNotIn('不存在', result['message'])
        known = self.s.request_password_reset({'email': self.admin['email']})
        self.assertEqual(known['message'], result['message'])

    def test_model_assist_stays_closed(self):
        result = self.s.assist_disabled(self.admin)
        self.assertFalse(result['enabled'])
        self.assertNotIn('建议规则', result['message'])

    def test_health_is_not_production_ready(self):
        health = self.s.health_payload()
        self.assertEqual(health['version'], '2.0.0')
        self.assertFalse(health['productionReady'])
        self.assertEqual(health['capabilities']['payouts'], 'ledger_only')

    def test_notifications_are_private(self):
        project = self.project()
        task = self.task(project)
        self.s.project_status(self.admin, project, {'status': 'active'})
        claimed = self.s.claim(self.e1, task)
        conf = self.s.task_detail(self.e1, task)['config']
        submission = self.s.submit(self.e1, claimed['id'], {
            'label': 'A', 'rationale': '回答甲给出了可核对的服务端约束。',
            'rubric': {name: 1 for name in conf['criteria']}, 'lease_epoch': claimed['lease_epoch']})['id']
        self.s.review(self.reviewer, submission, {'decision': 'accepted', 'note': '通过验收。'})
        own = self.s.notifications(self.e1)
        self.assertTrue(own['unread'])
        other = self.s.notifications(self.e2)
        self.assertFalse(any(item['user_id'] == 'expert1' for item in other['items']))


if __name__ == '__main__':
    unittest.main()

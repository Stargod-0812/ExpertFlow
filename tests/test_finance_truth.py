"""Ledger truth: one-cent checks, over-confirm, voucher idempotency, expert scope."""
import tempfile
import unittest
from pathlib import Path

from expertflow.security import Problem
from expertflow.service import Service

CONFIRM = '已核验外部付款凭证'


class FinanceTruthTests(unittest.TestCase):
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
        self.finance = self.s.user('finance')
        self.e1 = self.s.user('expert1')
        self.e2 = self.s.user('expert2')

    def tearDown(self):
        self.tmp.cleanup()

    def problem(self, status, fn, *args, **kwargs):
        with self.assertRaises(Problem) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.status, status, caught.exception.message)

    def payable(self):
        entries = [row for row in self.s.ledger(self.admin)['entries'] if row['status'] == 'payable']
        self.assertGreaterEqual(len(entries), 1)
        target = entries[0]
        self.assertGreater(target['amount_cents'], 1)
        return target

    def confirm(self, batch_id, ref, amount):
        return self.s.confirm_batch(self.finance, batch_id, {
            'external_ref': ref,
            'confirmation': CONFIRM,
            'amount_cents': amount,
        })

    def batch_view(self, batch_id, user=None):
        book = self.s.ledger(user or self.admin)
        return next(row for row in book['batches'] if row['id'] == batch_id)

    def test_one_cent_leaves_full_amount_partially_confirmed(self):
        target = self.payable()
        original = target['amount_cents']
        before = self.s.ledger(self.admin)['totals']
        batch = self.s.create_batch(self.admin, {'ledger_ids': [target['id']]})
        first = self.confirm(batch['id'], 'CENT-0001', 1)
        self.assertEqual(first['confirmed_cents'], 1)
        self.assertEqual(first['status'], 'partially_confirmed')
        after_book = self.s.ledger(self.admin)
        row = next(entry for entry in after_book['entries'] if entry['id'] == target['id'])
        self.assertEqual(row['amount_cents'], original)
        self.assertEqual(row['status'], 'partially_confirmed')
        self.assertNotEqual(row['status'], 'externally_paid')
        totals = after_book['totals']
        self.assertEqual(totals['externally_paid'], before['externally_paid'])
        self.assertLess(totals['externally_paid'], before['externally_paid'] + original)
        self.assertEqual(totals['partially_confirmed'], before['partially_confirmed'] + original)
        self.assertNotEqual(totals['partially_confirmed'] - before['partially_confirmed'], 1)
        evidence = self.batch_view(batch['id'])['evidence']
        self.assertEqual(sum(item['amount_cents'] for item in evidence), 1)

    def test_amount_above_remaining_is_rejected(self):
        target = self.payable()
        batch = self.s.create_batch(self.admin, {'ledger_ids': [target['id']]})
        view = self.batch_view(batch['id'])
        remaining = view['remaining_cents']
        self.assertEqual(remaining, batch['total_cents'])
        self.assertGreater(remaining, 0)
        self.problem(400, self.confirm, batch['id'], 'OVER-0001', remaining + 1)
        again = self.batch_view(batch['id'])
        self.assertNotEqual(again['status'], 'externally_paid')
        self.assertEqual(again['status'], 'prepared')
        self.assertEqual(again['confirmed_cents'], 0)
        self.assertEqual(again['evidence'], [])
        entry = next(row for row in self.s.ledger(self.admin)['entries'] if row['id'] == target['id'])
        self.assertNotEqual(entry['status'], 'externally_paid')

    def test_full_confirm_same_voucher_does_not_double(self):
        target = self.payable()
        original = target['amount_cents']
        batch = self.s.create_batch(self.admin, {'ledger_ids': [target['id']]})
        ref = 'FULL-0001'
        first = self.confirm(batch['id'], ref, original)
        self.assertEqual(first['status'], 'externally_paid')
        self.assertEqual(first['confirmed_cents'], original)
        second = self.confirm(batch['id'], ref, original)
        self.assertTrue(second['idempotent'])
        self.assertEqual(second['confirmed_cents'], first['confirmed_cents'])
        self.assertEqual(second['confirmed_cents'], original)
        view = self.batch_view(batch['id'])
        matched = [item for item in view['evidence'] if item['external_ref'] == ref]
        self.assertEqual(len(matched), 1)
        self.assertEqual(sum(item['amount_cents'] for item in view['evidence']), original)
        self.assertEqual(view['confirmed_cents'], original)
        self.assertEqual(view['status'], 'externally_paid')

    def test_expert_ledger_and_project_earnings_exclude_others(self):
        admin_entries = self.s.ledger(self.admin)['entries']
        admin_projects = {project['id']: project for project in self.s.projects(self.admin)}
        self.assertTrue(any(row['user_id'] == self.e1['id'] for row in admin_entries))
        self.assertTrue(any(row['user_id'] == self.e2['id'] for row in admin_entries))
        for expert in (self.e1, self.e2):
            book = self.s.ledger(expert)
            self.assertTrue(book['entries'])
            self.assertTrue(all(row['user_id'] == expert['id'] for row in book['entries']))
            visible = {row['id'] for row in book['entries']}
            foreign = [row for row in admin_entries if row['user_id'] != expert['id']]
            self.assertTrue(foreign)
            self.assertTrue(all(row['id'] not in visible for row in foreign))
            own = {}
            for row in book['entries']:
                own[row['project_id']] = own.get(row['project_id'], 0) + row['amount_cents']
            saw_other_money = False
            for project in self.s.projects(expert):
                earned = project['stats']['earned_cents']
                mine = own.get(project['id'], 0)
                self.assertLessEqual(earned, mine)
                full = admin_projects[project['id']]['stats']['earned_cents']
                if full > mine:
                    saw_other_money = True
                    self.assertLess(earned, full)
            self.assertTrue(saw_other_money)


if __name__ == '__main__':
    unittest.main()

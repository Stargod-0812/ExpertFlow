"""UI contract checks against web/app.js source text. No browser."""
import re
import unittest
from pathlib import Path


APP_JS = Path('/workspace/web/app.js')


class UiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = APP_JS.read_text(encoding='utf-8')

    def test_action_id_literals(self):
        required = (
            'ACT.AUTH.DEMO',
            'ACT.PROJECT.NEW',
            'ACT.IMPORT.VALIDATE',
            'ACT.PROJECT.PUBLISH',
            'ACT.ASSIGNMENT.CLAIM',
            'ACT.WORK.SAVE',
            'ACT.REVIEW.CLAIM',
            'ACT.ADMISSION.SUBMIT',
            'ACT.FINANCE.CREATE_BATCH',
            'ACT.FINANCE.CONFIRM_EVIDENCE',
            'ACT.DATASET.FREEZE',
            'ACT.EXAM.START',
        )
        for action_id in required:
            with self.subTest(action_id=action_id):
                self.assertIn(action_id, self.source)

        self.assertIn('ACT.WORK.SUBMIT', self.source)
        self.assertIn('提交审核', self.source)
        self.assertIn('data-action-id="ACT.WORK.SUBMIT"', self.source)
        self.assertIn("btn('保存草稿','save-draft','','text small')", self.source)
        self.assertIn("'save-draft':'ACT.WORK.SAVE'", self.source)
        self.assertIn('data-action-id="ACT.IMPORT.VALIDATE"', self.source)

    def test_decision_selects_do_not_preselect_accepted(self):
        review = re.search(
            r"select\('decision','审核决定',\{accepted:'[^']*',rejected:'[^']*'\},"
            r"'([^']*)',\{required:true,placeholder:'请选择审核决定'\}\)",
            self.source,
        )
        self.assertIsNotNone(review)
        self.assertEqual(review.group(1), '')
        self.assertNotEqual(review.group(1), 'accepted')
        self.assertNotRegex(
            self.source,
            r"select\('decision','审核决定',\{[^}]+\},'accepted'",
        )
        self.assertIn("value!==''&&k===String(value)?'selected':''", self.source)
        self.assertIn("${value?'':'selected'}", self.source)

        appeal = re.search(
            r"select\('decision','复核结论',\{[^}]*\},'([^']*)',"
            r"\{required:true,placeholder:'请选择复核结论'\}\)",
            self.source,
        )
        self.assertIsNotNone(appeal)
        self.assertEqual(appeal.group(1), '')
        self.assertIn('请选择复核结论', self.source)

        admission = re.search(
            r"select\('decision','审核决定',\{approved:'[^']*',rejected:'[^']*'\},"
            r"'([^']*)',\{required:true,placeholder:'请选择准入决定'\}\)",
            self.source,
        )
        self.assertIsNotNone(admission)
        self.assertEqual(admission.group(1), '')
        self.assertIn('请选择准入决定', self.source)

    def test_marketing_copy_and_workspace_tokens(self):
        self.assertNotIn('从专家经验', self.source)
        self.assertNotIn('class="hero"', self.source)
        for token in ('focus-work', 'partially_confirmed', 'lease_epoch', '运行预检'):
            with self.subTest(token=token):
                self.assertIn(token, self.source)

    def test_sidebar_version_is_2_0_0(self):
        self.assertIn('2.0.0', self.source)
        self.assertIn('本地工作区 · 2.0.0', self.source)
        self.assertNotIn('v1.0.0', self.source)


if __name__ == '__main__':
    unittest.main()

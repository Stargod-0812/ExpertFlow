"""Product-surface literals that must appear in web/app.js. No browser."""
import unittest
from pathlib import Path


APP_JS = Path('/workspace/web/app.js')

REQUIRED_LITERALS = (
    '打开审核',
    '#reviews/',
    '打开复核',
    '#appeals/',
    '打开裁决',
    '#adjudications/',
    '部分核验',
    '已全额核验',
    'partially_confirmed',
    'page-receipt',
    'state.receipt',
    'exclude-invalid',
    '请先对当前内容运行预检，再确认导入。',
    '通过只生成应付，不会自动写成数据集的最终结论。',
    '到期不清稿',
    '领取前单价已冻结',
)

REMOVED_LITERAL = "btn('检查并审核'"


class ProductSurfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = APP_JS.read_text(encoding='utf-8')

    def test_required_literals_are_present(self):
        for literal in REQUIRED_LITERALS:
            with self.subTest(literal=literal):
                self.assertIn(literal, self.source)

    def test_inspect_and_review_button_is_gone(self):
        self.assertNotIn(REMOVED_LITERAL, self.source)


if __name__ == '__main__':
    unittest.main()

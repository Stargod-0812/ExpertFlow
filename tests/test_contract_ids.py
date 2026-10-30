"""Contract checks for copied action/screen specs and app.js action-id literals.

app.js is not required to reference every action. Every ACT.<id> literal it
does contain must be a member of actions.json.
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPECS = ROOT / "contract" / "specs"
APP_JS = ROOT / "web" / "app.js"
# Action-id literals: ACT. then uppercase segments, digits, underscores, and dots.
ACT_LITERAL = re.compile(r"ACT\.[A-Z0-9_.]+")


def load_json(name):
    return json.loads((SPECS / name).read_text(encoding="utf-8"))


class ContractIdTests(unittest.TestCase):
    def test_actions_parse_unique_ids_over_100(self):
        actions = load_json("actions.json")
        self.assertIsInstance(actions, list)
        ids = [row["id"] for row in actions]
        duplicates = sorted({item for item in ids if ids.count(item) > 1})
        if duplicates:
            print("重复 action id:", duplicates)
        self.assertEqual(duplicates, [])
        self.assertGreater(len(ids), 100)
        self.assertEqual(len(ids), len(set(ids)))

    def test_screens_json_has_37_screens(self):
        screens = load_json("screens.json")
        self.assertIsInstance(screens, list)
        self.assertEqual(len(screens), 37)

    def test_app_js_action_literals_exist_in_actions(self):
        known = {row["id"] for row in load_json("actions.json")}
        referenced = set(ACT_LITERAL.findall(APP_JS.read_text(encoding="utf-8")))
        missing = sorted(referenced - known)
        if missing:
            print("差集:", missing)
        # Do not drop this assertion to make the suite pass.
        self.assertEqual(
            missing,
            [],
            "app.js 引用了 actions.json 中不存在的 action id: %s" % missing,
        )


if __name__ == "__main__":
    unittest.main()

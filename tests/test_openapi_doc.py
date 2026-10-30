"""document() matches Handler.handle_request and covers the public surface."""
import re
import unittest
from pathlib import Path

from expertflow.openapi_doc import document

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "expertflow" / "server.py"
NOTE = "由当前路由手写对照，不是框架生成的 OpenAPI"

# method, path, login required
REQUIRED = (
    ("GET", "/api/health", False),
    ("POST", "/api/auth/login", False),
    ("POST", "/api/auth/reset", False),
    ("GET", "/api/recruitment/public", False),
    ("POST", "/api/jobs", True),
    ("POST", "/api/projects/{id}/import-preview", True),
    ("POST", "/api/assist", True),
    ("GET", "/api/notifications", True),
    ("POST", "/api/ops/backup", True),
)


def _expand(pattern: str) -> list[str]:
    token = "\x00ID\x00"
    pattern = pattern.replace("[^/]+", token)
    group = re.search(r"\(([^)]+)\)", pattern)
    if group:
        parts = [
            pattern[: group.start()] + option + pattern[group.end() :]
            for option in group.group(1).split("|")
        ]
    else:
        parts = [pattern]
    return [part.replace(token, "{id}") for part in parts]


def routes_from_server() -> list[tuple[str, str, bool]]:
    """Replay handle_request branches. Static files and /api/v2 specs are absent."""
    text = SERVER.read_text(encoding="utf-8")
    start = text.index("    def handle_request(")
    head, body = text[:start], text[start:]
    verbs = re.findall(r"def do_([A-Z]+)\(", head)
    lines = body.splitlines()
    login_line = next(
        index for index, line in enumerate(lines) if "require(user is not None" in line
    )
    found: list[tuple[str, str, bool]] = []
    for index, line in enumerate(lines):
        if "re.fullmatch" not in line and "path=='" not in line and "path in (" not in line:
            continue
        if "re.fullmatch" in line:
            paths = _expand(re.search(r"re\.fullmatch\(r'([^']+)',path\)", line).group(1))
        elif "path in (" in line:
            paths = re.findall(r"'(/api/[^']+)'", line[line.index("path in (") :])
        else:
            paths = re.findall(r"path=='(/api/[^']+)'", line)
        if not paths:
            continue
        methods = re.findall(r"method=='([A-Z]+)'", line)
        if not methods:
            if paths != ["/api/health"]:
                raise AssertionError("route branch has no method: " + line.strip())
            methods = verbs
        login = index > login_line
        for method in methods:
            for path in paths:
                found.append((method, path, login))
    return found


class OpenApiDocTests(unittest.TestCase):
    def test_note_and_required_routes(self):
        doc = document()
        self.assertEqual(doc["note"], NOTE)
        self.assertIsInstance(doc["paths"], list)
        indexed = {}
        for item in doc["paths"]:
            self.assertEqual(set(item), {"path", "method", "login"})
            self.assertIsInstance(item["login"], bool)
            self.assertTrue(item["path"].startswith("/api/"))
            key = (item["method"], item["path"])
            self.assertNotIn(key, indexed)
            indexed[key] = item["login"]
        for method, path, login in REQUIRED:
            self.assertIn((method, path), indexed)
            self.assertIs(indexed[(method, path)], login)

    def test_matches_server_branches(self):
        actual = [
            (item["method"], item["path"], item["login"]) for item in document()["paths"]
        ]
        self.assertEqual(actual, routes_from_server())
        paths = {path for _, path, _ in actual}
        self.assertNotIn("/api/v2/auth/login", paths)
        self.assertNotIn("/favicon.ico", paths)
        self.assertNotIn("/api/payouts", {path for method, path, _ in actual if method == "GET"})

    def test_absent_contract_only_paths(self):
        paths = {item["path"] for item in document()["paths"]}
        self.assertFalse(any(path.startswith("/api/v2/") for path in paths))
        self.assertNotIn("/api/auth/recovery/request", paths)


if __name__ == "__main__":
    unittest.main()

"""CLI worker drains a maintenance.expire job from the database queue."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from expertflow.service import Service


class WorkerCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'data'
        self.service = Service(self.path, 'demo')

    def tearDown(self):
        self.tmp.cleanup()

    def test_once_succeeds_expire_job(self):
        user = self.service.user('admin')
        job = self.service.enqueue_job(user, {'kind': 'maintenance.expire'})
        proc = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'worker.py'), '--data-dir', str(self.path), '--once'],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        printed = json.loads(lines[0])
        self.assertEqual(printed['processed'], [{'id': job['id'], 'status': 'succeeded'}])
        self.assertNotIn('payload', lines[0])
        self.assertEqual(self.service.jobs(user, job['id'])['status'], 'succeeded')


if __name__ == '__main__':
    unittest.main()

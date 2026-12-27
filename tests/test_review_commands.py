import subprocess
import sys
import unittest
from pathlib import Path


class ReviewCommandsTests(unittest.TestCase):
    def test_review_commands(self):
        root = Path(__file__).resolve().parents[1]
        completed = subprocess.run(
            [sys.executable, "tests/scenarios/review_commands.py"],
            cwd=root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

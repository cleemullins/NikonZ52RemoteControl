"""Clearing the camera's memory before connecting: it must never stop a connect.     python -m unittest discover tests"""
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nikcontrol import camera  # noqa: E402


class ClearMemory(unittest.TestCase):
    def run_with(self, **result):
        with mock.patch.object(camera.subprocess, "run", **result) as run:
            return camera.clear_memory(), run

    def test_sends_delete_all_without_the_sdk(self):
        answer = types.SimpleNamespace(stdout='{"ok":true,"operation":"0x90c3","response":"0x2001","values":[]}\n')
        got, run = self.run_with(return_value=answer)
        self.assertEqual((got["ok"], got["response"]), (True, "0x2001"))
        self.assertEqual(run.call_args[0][0][1:], ["mtp", "0x90C3", "0"])

    def test_a_refusal_is_reported_not_raised(self):
        got, _ = self.run_with(return_value=types.SimpleNamespace(stdout='{"ok":false,"operation":"0x90c3","response":"0x2019","values":[]}\n'))
        self.assertEqual((got["ok"], got["response"]), (False, "0x2019"))

    def test_a_stuck_or_missing_program_is_reported_not_raised(self):
        for problem in (subprocess.TimeoutExpired("nikcam", 20), FileNotFoundError("nikcam.exe"), None):
            got, _ = self.run_with(side_effect=problem) if problem else self.run_with(return_value=types.SimpleNamespace(stdout=""))
            self.assertFalse(got["ok"])
            self.assertTrue(got["error"])


if __name__ == "__main__":
    unittest.main()

"""python -m unittest discover tests     (no camera needed)"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nikcontrol import processes  # noqa: E402


class End(unittest.TestCase):
    def test_ends_a_process_by_pid_and_name_only(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(p.kill)
        time.sleep(0.5)
        name = processes.processes()[p.pid][0]
        self.assertEqual(processes.end(p.pid, "something-else.exe"), "gone")        # a reused pid must not be ended
        self.assertIsNone(p.poll())
        self.assertEqual(processes.end(p.pid, name), "ended")
        self.assertEqual(processes.end(p.pid, name), "gone")

    def test_ends_leftovers_but_not_processes_in_use(self):
        """A copy of ping.exe stands in for the camera process."""
        folder = tempfile.mkdtemp()
        exe = os.path.join(folder, f"stand-in-{os.getpid()}.exe")
        shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "PING.EXE"), exe)
        self.addCleanup(shutil.rmtree, folder, True)
        start = f"import subprocess; p = subprocess.Popen([{exe!r}, '-n', '60', '127.0.0.1'], stdin=-3, stdout=-3, stderr=-3, creationflags=0x08000000); print(p.pid)"
        orphan = int(subprocess.run([sys.executable, "-c", start], capture_output=True, text=True).stdout)
        mine = subprocess.Popen([exe, "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(mine.wait)
        self.addCleanup(mine.kill)
        self.assertEqual(processes.end_leftovers(os.path.basename(exe)), [(orphan, "ended")])
        self.assertIsNone(mine.poll())


if __name__ == "__main__":
    unittest.main()

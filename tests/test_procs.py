"""Cancel must stop a child and the programs it started, or the job never ends."""

import subprocess
import sys
import time
import unittest
from unittest import mock

from quantizer import jobs, procs

# A parent that starts a grandchild sharing its output, then waits: the shape of a Windows venv python.exe.
TREE = ("import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print('started', flush=True)\n"
        "time.sleep(60)\n")


class KillTree(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "POSIX process groups")
    def test_grandchild_stops_and_output_closes(self):
        p = subprocess.Popen([sys.executable, "-c", TREE], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                             start_new_session=True)
        self.assertEqual(p.stdout.readline().strip(), b"started")
        t0 = time.monotonic()
        procs.kill_tree(p)
        p.stdout.read()                       # blocks while any program in the tree holds the pipe
        p.wait(10)
        p.stdout.close()
        self.assertLess(time.monotonic() - t0, 8)

    def test_ended_process_is_left_alone(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        procs.kill_tree(p)                    # no error

    def test_windows_uses_taskkill_on_the_tree(self):
        p = mock.Mock(pid=4242)
        p.poll.return_value = None
        p.wait.return_value = 0
        with mock.patch.object(procs.sys, "platform", "win32"), mock.patch.object(procs.subprocess, "run") as run:
            procs.kill_tree(p)
        args = run.call_args[0][0]
        self.assertEqual(args, ["taskkill", "/F", "/T", "/PID", "4242"])
        p.send_signal.assert_not_called()


class JobCancel(unittest.TestCase):
    def test_cancel_kills_the_running_program(self):
        job = jobs.Job.__new__(jobs.Job)
        job.cancelled = jobs.threading.Event()
        job.proc = mock.Mock()
        with mock.patch.object(jobs.procs, "kill_tree") as kill:
            job.cancel()
        self.assertTrue(job.cancelled.is_set())
        kill.assert_called_once_with(job.proc)


if __name__ == "__main__":
    unittest.main()

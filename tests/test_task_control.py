import subprocess
import unittest

from backend.task_control import TaskControl


class TaskControlTests(unittest.TestCase):
    def test_request_cancel_terminates_tracked_process(self):
        proc = subprocess.Popen(["sleep", "30"])
        ctrl = TaskControl("test-task")
        ctrl.track_pid(proc.pid)

        ctrl.request_cancel()

        exited = False
        try:
            proc.wait(timeout=5)
            exited = True
        except subprocess.TimeoutExpired:
            proc.kill()
            raise

        self.assertTrue(exited, "process should exit after cancellation")
        self.assertTrue(ctrl.is_cancelled())
        ctrl.release_pid(proc.pid)
        self.assertEqual(ctrl.tracked_pids(), [])


if __name__ == "__main__":
    unittest.main()


import subprocess
import tempfile
import threading
import time
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import app
from activity import CONTEXT, command_context
from reporting import ReportCancelled


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = app.QuotaApp(Path(self.temp.name) / "history.sqlite3")

    def test_standalone_read_can_be_cancelled_and_activity_stays_responsive(self):
        entered = threading.Event()
        errors = []
        def azure(*args):
            entered.set()
            CONTEXT.cancel.wait(timeout=5)
            if CONTEXT.cancel.is_set():
                raise ReportCancelled("Read cancelled.")
        def work():
            try:
                self.app.cli("account", "list", "--all")
            except ReportCancelled as error:
                errors.append(str(error))
        with patch("app.az", side_effect=azure):
            thread = threading.Thread(target=work)
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                snapshot = self.app.activity.snapshot()
                self.assertEqual(snapshot["active"][0]["status"], "Running")
                self.assertTrue(snapshot["active"][0]["canCancel"])
                self.app.activity.cancel(snapshot["active"][0]["id"])
            finally:
                self.app.activity.cancel()
                thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, ["Read cancelled."])
        self.assertEqual(self.app.activity.snapshot()["recent"][0]["status"], "Cancelled")

    def test_stop_reads_does_not_cancel_or_mark_write_commands_cancellable(self):
        entered, release = threading.Event(), threading.Event()
        def azure(*args):
            entered.set(); release.wait(timeout=5)
            self.assertFalse(CONTEXT.cancel.is_set())
            return {}
        with patch("app.az", side_effect=azure):
            thread = threading.Thread(target=lambda: self.app.cli("quota", "update"))
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                snapshot = self.app.activity.snapshot()
                self.assertFalse(snapshot["active"][0]["canCancel"])
                self.assertEqual(snapshot["active"][0]["timeout"], 180)
                self.assertEqual(self.app.activity.cancel(), [])
            finally:
                release.set(); thread.join(timeout=5)

    def test_queued_read_is_visible_and_can_be_stopped_before_it_launches(self):
        self.app.activity.slots = threading.BoundedSemaphore(1)
        self.app.activity.slots.acquire()
        errors = []
        def work():
            try:
                self.app.cli("account", "list", "--all")
            except ReportCancelled as error:
                errors.append(str(error))
        with patch("app.az") as command:
            thread = threading.Thread(target=work)
            thread.start()
            try:
                deadline = time.monotonic() + 2
                while not self.app.activity.snapshot()["active"] and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(self.app.activity.snapshot()["active"][0]["status"], "Queued")
                self.app.activity.cancel()
                thread.join(timeout=2)
                self.assertFalse(thread.is_alive())
                command.assert_not_called()
                self.assertEqual(errors, ["Read cancelled by the user."])
            finally:
                self.app.activity.slots.release()
                thread.join(timeout=5)

    def test_catalog_cache_avoids_repeated_azure_queries_and_can_be_refreshed(self):
        def azure(*args):
            return {"value": [{"name": "eastus", "displayName": "East US"}]} if args[0] == "rest" else []
        with patch("app.az", side_effect=azure) as command:
            self.app.catalog("00000000-0000-0000-0000-000000000001")
            self.app.catalog("00000000-0000-0000-0000-000000000001")
            self.assertEqual(command.call_count, 2)
            self.app.catalog("00000000-0000-0000-0000-000000000001", refresh=True)
            self.assertEqual(command.call_count, 4)

    def test_real_cli_wrapper_stops_specific_process_on_read_cancellation(self):
        cancel = threading.Event()
        process = Mock(pid=123456, returncode=0)
        process.poll.return_value = None
        def communicate(**kwargs):
            if not cancel.is_set():
                cancel.set()
                raise subprocess.TimeoutExpired("az", 0.25)
            return ("", "")
        process.communicate.side_effect = communicate
        with patch("app.shutil.which", return_value="az.exe"), \
                patch("app.subprocess.Popen", return_value=process), \
                patch("app.subprocess.run") as stop, command_context(cancel=cancel):
            with self.assertRaises(ReportCancelled):
                app.az("quota", "list")
        command = stop.call_args.args[0]
        self.assertIn("Stop-Process -Id 123456", command[-1])

    def test_real_cli_wrapper_has_a_bounded_read_timeout(self):
        process = Mock(pid=123456, returncode=0)
        process.poll.return_value = None
        process.communicate.return_value = ("", "")
        with patch("app.shutil.which", return_value="az.exe"), \
                patch("app.subprocess.Popen", return_value=process), \
                patch("app.subprocess.run") as stop, \
                patch("app.time.monotonic", side_effect=[0, 2]), command_context(timeout=1):
            with self.assertRaises(app.AppError) as error:
                app.az("quota", "list")
        self.assertEqual(error.exception.status, 504)
        stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()

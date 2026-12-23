import threading
import unittest
from unittest.mock import Mock, patch

from interface import DispatcherWindow


class SftpReprocessTests(unittest.TestCase):
    def test_reprocessing_resets_cursors_and_starts_selected_logs(self):
        events = []
        selected_path = "/logs/terminal.log"
        window = object.__new__(DispatcherWindow)
        window.file_tree = Mock()
        window.file_tree.selection.return_value = ["file-1"]
        window.file_paths = {"file-1": selected_path}
        window.start_line_var = Mock()
        window.start_line_var.get.return_value = ""
        window.monitoring = False
        window.monitor_worker = None
        window.auto_send_enabled = False
        window.auto_send_thread = None
        window.root = None
        window.dispatcher = Mock()
        window.dispatcher.reset_sftp_cursors_from_line.return_value = 1
        window._confirm_sftp_host_key = Mock()
        window._start_worker = lambda operation: operation(
            threading.Event(),
            events.append,
        )

        with patch("interface.messagebox.askyesno", return_value=True):
            window.reset_selected_sftp_cursors()

        window.dispatcher.reset_sftp_cursors_from_line.assert_called_once_with(
            [selected_path],
            1,
            unittest.mock.ANY,
            window._confirm_sftp_host_key,
        )
        self.assertEqual(
            events[1],
            {
                "type": "sftp_reprocess_start",
                "paths": [selected_path],
            },
        )
        self.assertEqual(events[2]["status"], "reset")

    def test_reprocessing_starts_at_requested_line(self):
        events = []
        window = object.__new__(DispatcherWindow)
        window.file_tree = Mock()
        window.file_tree.selection.return_value = ["file-1"]
        window.file_paths = {"file-1": "/logs/terminal.log"}
        window.start_line_var = Mock()
        window.start_line_var.get.return_value = "42"
        window.monitoring = False
        window.monitor_worker = None
        window.auto_send_enabled = False
        window.auto_send_thread = None
        window.root = None
        window.dispatcher = Mock()
        window.dispatcher.reset_sftp_cursors_from_line.return_value = 1
        window._confirm_sftp_host_key = Mock()
        window._start_worker = lambda operation: operation(
            threading.Event(),
            events.append,
        )

        with patch("interface.messagebox.askyesno", return_value=True):
            window.reset_selected_sftp_cursors()

        window.dispatcher.reset_sftp_cursors_from_line.assert_called_once_with(
            ["/logs/terminal.log"],
            42,
            unittest.mock.ANY,
            window._confirm_sftp_host_key,
        )
        self.assertIn("desde la línea 42", events[2]["message"])

    def test_blank_start_line_defaults_to_first_line_and_invalid_values_fail(self):
        self.assertEqual(DispatcherWindow._parse_start_line(""), 1)
        self.assertEqual(DispatcherWindow._parse_start_line("  12 "), 12)
        with self.assertRaises(ValueError):
            DispatcherWindow._parse_start_line("abc")
        with self.assertRaises(ValueError):
            DispatcherWindow._parse_start_line("0")


if __name__ == "__main__":
    unittest.main()

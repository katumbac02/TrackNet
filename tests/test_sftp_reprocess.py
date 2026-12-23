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
        window.monitoring = False
        window.monitor_worker = None
        window.auto_send_enabled = False
        window.auto_send_thread = None
        window.root = None
        window.dispatcher = Mock()
        window.dispatcher.database.reset_sftp_cursors.return_value = 1
        window._start_worker = lambda operation: operation(
            threading.Event(),
            events.append,
        )

        with patch("interface.messagebox.askyesno", return_value=True):
            window.reset_selected_sftp_cursors()

        window.dispatcher.database.reset_sftp_cursors.assert_called_once_with(
            [selected_path]
        )
        self.assertEqual(
            events[1],
            {
                "type": "sftp_reprocess_start",
                "paths": [selected_path],
            },
        )
        self.assertEqual(events[2]["status"], "reset")


if __name__ == "__main__":
    unittest.main()

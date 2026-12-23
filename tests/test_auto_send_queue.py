import logging
import queue
import threading
import unittest
from uuid import uuid4

from interface import DispatcherWindow


class AutoSendQueueTests(unittest.TestCase):
    def test_sent_position_is_removed_and_counts_decrease_by_one(self):
        class FakeValue:
            def __init__(self, value=""):
                self.value = value

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        class FakeTree:
            def __init__(self, item_ids):
                self.item_ids = set(item_ids)

            def exists(self, item_id):
                return item_id in self.item_ids

            def delete(self, item_id):
                self.item_ids.remove(item_id)

        processing_id = uuid4()
        position_refs = [(processing_id, index) for index in range(3)]
        window = object.__new__(DispatcherWindow)
        window.stats = {
            "detectados": FakeValue("3"),
            "procesados": FakeValue("3"),
            "enviados": FakeValue("0"),
            "confirmados": FakeValue("0"),
        }
        window.status_text = FakeValue()
        window.positions_count = FakeValue()
        window.position_count_suffix = "posiciones cargadas"
        window.positions_rows = [{"registro_id": index} for index in range(3)]
        window.position_item_ids = {
            position_ref: str(index)
            for index, position_ref in enumerate(position_refs)
        }
        window.sent_position_refs = set()
        window.sftp_position_refs = set(position_refs)
        window.sftp_positions_detected = 3
        window.positions_tree = FakeTree(["0", "1", "2"])
        window.position_details = {
            str(index): row
            for index, row in enumerate(window.positions_rows)
        }

        window._handle_event(
            {
                "type": "position_result",
                "processing_id": str(processing_id),
                "position_index": 1,
                "sent_records": 1,
                "confirmed_records": 1,
                "total_records": 3,
                "status": "confirmed",
                "message": "confirmada",
            }
        )

        self.assertEqual(window.positions_tree.item_ids, {"0", "2"})
        self.assertEqual(window.stats["detectados"].get(), "2")
        self.assertEqual(window.stats["procesados"].get(), "2")
        self.assertEqual(window.positions_count.get(), "2 posiciones cargadas")
        self.assertEqual(window.sftp_positions_detected, 2)
        self.assertNotIn((processing_id, 1), window.sftp_position_refs)

    def test_new_positions_are_queued_in_detection_order_when_enabled(self):
        class FakeValue:
            def set(self, value):
                self.value = value

        window = object.__new__(DispatcherWindow)
        window.active_processing_id = None
        window.positions_rows = []
        window.position_run_refs = []
        window.auto_send_enabled = True
        window.auto_send_queue = queue.Queue()
        window.position_render_offset = 0
        window.positions_generation = 0
        window._render_positions_batch = lambda generation: None
        window.position_item_ids = {}
        window.sent_position_refs = set()
        window.sftp_position_refs = set()
        window.positions_count = FakeValue()
        window.position_count_suffix = "posiciones procesadas durante seguimiento"
        window.sftp_positions_detected = 0
        window.stats = {
            "detectados": FakeValue(),
            "procesados": FakeValue(),
        }
        window.status_text = FakeValue()
        window.sftp_refresh_pending = True

        processing_ids = [uuid4(), uuid4()]
        for line_number, processing_id in enumerate(processing_ids, start=1):
            window._handle_event(
                {
                    "type": "sftp_position",
                    "processing_id": str(processing_id),
                    "position": {"posiciones": [{"registro_id": line_number}]},
                    "line_number": line_number,
                }
            )

        self.assertEqual(
            [window.auto_send_queue.get_nowait() for _ in processing_ids],
            [(processing_id, (0,)) for processing_id in processing_ids],
        )
        self.assertIn("cola de envío automático", window.status_text.value)

    def test_sends_queued_position_batches_in_fifo_order(self):
        queued_positions = [
            (uuid4(), (0,)),
            (uuid4(), (0,)),
            (uuid4(), (1,)),
        ]
        sent_batches = []
        stop_event = threading.Event()

        class FakeDispatcher:
            def send_selected_positions(self, positions, stop, emit):
                del stop, emit
                sent_batches.append(positions)
                if len(sent_batches) == len(queued_positions):
                    stop_event.set()

        window = object.__new__(DispatcherWindow)
        window.dispatcher = FakeDispatcher()
        window.logger = logging.getLogger("auto-send-queue-test")
        window.events = queue.Queue()
        window.auto_send_queue = queue.Queue()
        for position_batch in queued_positions:
            window.auto_send_queue.put(position_batch)

        window._auto_send_loop(stop_event)

        self.assertEqual(
            sent_batches,
            [
                [(processing_id, index) for index in indexes]
                for processing_id, indexes in queued_positions
            ],
        )
        self.assertEqual(window.auto_send_queue.unfinished_tasks, 0)
        self.assertEqual(window.events.get_nowait(), {"type": "auto_send_refresh"})
        self.assertEqual(window.events.get_nowait(), {"type": "auto_send_refresh"})
        self.assertEqual(window.events.get_nowait(), {"type": "auto_send_refresh"})
        self.assertEqual(window.events.get_nowait(), {"type": "auto_send_stopped"})


if __name__ == "__main__":
    unittest.main()

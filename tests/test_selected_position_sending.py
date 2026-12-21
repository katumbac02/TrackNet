import json
import logging
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

from dispatcher import Dispatcher


class FakeDatabase:
    def __init__(self, output_path: Path) -> None:
        self.output_path = output_path
        self.updates = []

    def get_run_to_send(self, processing_id):
        del processing_id
        return "parsed", 3, str(self.output_path)

    def update_run(self, processing_id, **kwargs):
        self.updates.append((processing_id, kwargs))


class SelectedPositionSendingTests(unittest.TestCase):
    def test_sends_each_selected_position_and_not_unselected_rows(self):
        processing_id = uuid4()
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "positions.json"
            output_path.write_text(
                json.dumps(
                    {
                        "envio_id": "test-envio",
                        "posiciones": [
                            {"registro_id": 10, "paneles": []},
                            {"registro_id": 11, "paneles": []},
                            {"registro_id": 12, "paneles": []},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            dispatcher = object.__new__(Dispatcher)
            dispatcher.database = FakeDatabase(output_path)
            dispatcher.logger = logging.getLogger("selected-position-test")
            dispatcher._send_position = Mock(
                return_value=("confirmed", True, None)
            )
            events = []

            dispatcher.send_selected_positions(
                [(processing_id, 0), (processing_id, 2)],
                threading.Event(),
                events.append,
            )

        sent_indexes = [
            call.args[1] for call in dispatcher._send_position.call_args_list
        ]
        self.assertEqual(sent_indexes, [0, 2])
        self.assertEqual(dispatcher.database.updates[-1][1]["status"], "partial")
        self.assertEqual(dispatcher.database.updates[-1][1]["sent_records"], 2)
        self.assertEqual(dispatcher.database.updates[-1][1]["confirmed_records"], 2)
        self.assertEqual(events[-1]["type"], "finished")


if __name__ == "__main__":
    unittest.main()

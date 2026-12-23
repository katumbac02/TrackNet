import unittest
from uuid import uuid4

from interface import DispatcherWindow


class FakePositionsTree:
    def __init__(self):
        self.inserted = {}

    def insert(self, _parent, _index, iid, values):
        self.inserted[iid] = values


class PositionRenderingTests(unittest.TestCase):
    def test_processed_positions_show_panic_button_and_text(self):
        window = object.__new__(DispatcherWindow)
        window.positions_generation = 3
        window.position_render_offset = 0
        window.positions_rows = [
            {
                "registro_id": 41,
                "viaje": {"viaje_id": "8871"},
                "encendido": True,
                "boton_panico": True,
                "puertas": [],
                "paneles": [
                    {"texto": "100000481-12-22-2026-20:56:52.wav"}
                ],
            }
        ]
        window.position_run_refs = [(uuid4(), 0)]
        window.sent_position_refs = set()
        window.position_details = {}
        window.positions_tree = FakePositionsTree()

        window._render_positions_batch(3)

        self.assertEqual(window.positions_tree.inserted["0"][11], "Sí")
        self.assertEqual(
            window.positions_tree.inserted["0"][15],
            "100000481-12-22-2026-20:56:52.wav",
        )


if __name__ == "__main__":
    unittest.main()

"""Deterministic event-order tests; no decoder or GL context required."""

import unittest
from unittest.mock import patch

from player import VideoWidget
from PySide6.QtWidgets import QApplication


class FakeMpv:
    def __init__(self):
        self.render_context = True
        self.events = []
        self.loads = []

    def load(self, filename, request_id):
        self.loads.append(request_id)

    def poll_event(self):
        return self.events.pop(0) if self.events else None

    def error_string(self, code):
        return f"error {code}"

    def close(self, finished):
        finished()


class LifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.mpv = FakeMpv()
        with patch("player.Mpv", return_value=self.mpv):
            self.widget = VideoWidget(None)
        self.widget._event_timer.stop()
        self.events = []
        self.widget.lifecycle.connect(self.events.append)

    def tearDown(self):
        self.mpv.render_context = False
        self.widget.shutdown()

    def push(self, *events):
        self.mpv.events.extend(events)
        self.widget._consume_events()

    def test_coalescing_and_stale_lifecycle(self):
        w = self.widget
        first = w.load_file("first")
        w.load_file("discarded")
        latest = w.load_file("latest")
        self.assertEqual(self.mpv.loads, [first])
        self.push({"id": 6, "entry_id": 10}, {"id": 8},
                  {"id": 5, "request_id": first, "error": 0})
        self.assertEqual(self.mpv.loads, [first, latest])
        self.assertEqual(self.events, [])
        self.push({"id": 7, "entry_id": 10, "reason": 4, "file_error": -13},
                  {"id": 5, "request_id": latest, "error": 0},
                  {"id": 6, "entry_id": 11}, {"id": 8})
        self.assertEqual([e["state"] for e in self.events], ["start", "loaded"])
        self.assertTrue(all(e["generation"] == latest and e["entry_id"] == 11 for e in self.events))
        self.push({"id": 7, "entry_id": 10, "reason": 4, "file_error": -13},
                  {"id": 7, "entry_id": 11, "reason": 4, "file_error": -13})
        self.assertEqual(self.events[-1]["state"], "error")
        self.assertEqual(self.events[-1]["generation"], latest)

    def test_redirected_entry_is_not_assigned_to_new_request(self):
        w = self.widget
        first = w.load_file("playlist")
        self.push({"id": 5, "request_id": first, "error": 0}, {"id": 6, "entry_id": 10})
        latest = w.load_file("latest")
        self.events.clear()
        self.push({"id": 7, "entry_id": 10, "reason": 5, "file_error": 0,
                   "insert_id": 11, "insert_count": 1},
                  {"id": 6, "entry_id": 11}, {"id": 8},
                  {"id": 7, "entry_id": 11, "reason": 2, "file_error": 0},
                  {"id": 5, "request_id": latest, "error": 0},
                  {"id": 6, "entry_id": 12}, {"id": 8})
        self.assertEqual([(e["generation"], e["state"], e["entry_id"]) for e in self.events],
                         [(latest, "start", 12), (latest, "loaded", 12)])

    def test_unknown_start_can_be_misattributed(self):
        # START_FILE has no command ID. Model a delayed unrelated entry arriving
        # before the start actually caused by this request: they are indistinguishable.
        w = self.widget
        generation = w.load_file("latest")
        self.push({"id": 6, "entry_id": 90}, {"id": 8},
                  {"id": 5, "request_id": generation, "error": 0},
                  {"id": 6, "entry_id": 91}, {"id": 8})
        self.assertEqual([(e["generation"], e["state"], e["entry_id"]) for e in self.events],
                         [(generation, "start", 90), (generation, "loaded", 90)])

    def test_failed_reply_and_shutdown_with_pending(self):
        w = self.widget
        first = w.load_file("first")
        latest = w.load_file("latest")
        self.push({"id": 5, "request_id": first, "error": -12})
        self.assertEqual(self.events, [])
        self.assertEqual(self.mpv.loads, [first, latest])
        self.mpv.render_context = False
        w.shutdown()
        self.push({"id": 5, "request_id": latest, "error": -12})
        self.assertEqual(self.events, [])

    def test_overflow_fails_closed(self):
        w = self.widget
        failures = []
        w.failed.connect(failures.append)
        w.load_file("first")
        self.push({"id": 24})
        self.assertTrue(failures)
        with self.assertRaises(RuntimeError):
            w.load_file("latest")


if __name__ == "__main__":
    unittest.main()

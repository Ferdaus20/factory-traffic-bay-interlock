"""Domain-engine tests (run with `python manage.py test traffic`).

These test the pure engine only — no HTTP — so they run fast and prove the
safety invariants directly.
"""

from datetime import datetime, timedelta, timezone

from django.test import TestCase

from core import engine


def _now():
    return datetime.now(timezone.utc)


class EngineTests(TestCase):
    def test_no_conflicting_greens(self):
        for phase in ("NS_GREEN", "EW_GREEN", "NS_YELLOW", "EW_YELLOW", "ALL_RED"):
            signals = engine.signals_for_phase(phase)
            engine.validate_signals(signals)  # must not raise
        with self.assertRaises(ValueError):
            engine.validate_signals(
                {"NORTH": "GREEN", "SOUTH": "GREEN", "EAST": "GREEN", "WEST": "GREEN"})

    def test_safe_transition_sequence(self):
        state = engine.new_state(_now(), "NS")
        notes = engine.request_axis(state, "EW", _now())
        self.assertEqual(state["phase"], "NS_YELLOW")
        self.assertEqual(state["desired_signals"]["NORTH"], "YELLOW")
        # YELLOW (5s) -> ALL_RED (2s) -> EW_GREEN, never direct GREEN->GREEN.
        later = _now() + timedelta(seconds=6)
        engine.tick(state, later)
        self.assertEqual(state["phase"], "ALL_RED")
        later = _now() + timedelta(seconds=9)
        engine.tick(state, later)
        self.assertEqual(state["phase"], "EW_GREEN")
        self.assertEqual(state["desired_signals"]["EAST"], "GREEN")
        self.assertTrue(notes)

    def test_scoring_starvation_bonus(self):
        now = _now()
        queues = {"NORTH": 0, "SOUTH": 0, "EAST": 1, "WEST": 0}
        waited = {"NORTH": None, "SOUTH": None,
                  "EAST": now - timedelta(seconds=90), "WEST": None}
        score = engine.score_for_axis_detailed(queues, waited, "EW", now, 0)
        # 1*2 + 0 + 90/10 + 5 starvation = 16
        self.assertAlmostEqual(score, 16.0)

    def test_scoring_queue_beats_empty(self):
        now = _now()
        queues = {"NORTH": 3, "SOUTH": 0, "EAST": 0, "WEST": 0}
        waited = {d: None for d in engine.DIRECTIONS}
        self.assertGreater(
            engine.score_for_axis_detailed(queues, waited, "NS", now, 0),
            engine.score_for_axis_detailed(queues, waited, "EW", now, 0))

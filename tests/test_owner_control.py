"""OwnerControl: read-only requests must not make a module look busy or changed (tray Quit/Restart)."""
import unittest

from shp_ai_fill.shared.supervision import OwnerControl


class OwnerControlTests(unittest.TestCase):
    def control(self):
        return OwnerControl("token", busy=lambda: False, loaded=lambda: False)

    def test_status_poll_in_flight_is_not_busy_or_a_change(self):
        control = self.control()
        before = control.snapshot()
        for path in ("/api/status", "/api/job", "/api/pc/status", "/api/presets", "/api/setup", "/api/health",
                     "/api/segment/status"):  # the Select tab reloads this when the window regains focus
            with control.work(path):
                state = control.snapshot()
                self.assertFalse(state["busy"], path)
                self.assertEqual(state["revision"], before["revision"], path)
        self.assertEqual(control.snapshot(), before)

    def test_other_requests_are_busy_and_change_the_revision(self):
        control = self.control()
        with control.work("/api/run"):
            state = control.snapshot()
            self.assertTrue(state["busy"])
            self.assertEqual(state["revision"], 1)
        self.assertFalse(control.snapshot()["busy"])


if __name__ == "__main__":
    unittest.main()

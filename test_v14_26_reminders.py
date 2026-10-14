"""Focused durable local reminder tests; generated owners only."""
from __future__ import annotations

import importlib
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone

from orchestration import reminders


class ReminderTests(unittest.TestCase):
    def setUp(self):
        self.owner = "v1426_test_owner_" + uuid.uuid4().hex[:16]
        self.other = "v1426_test_owner_" + uuid.uuid4().hex[:16]

    def tearDown(self):
        reminders.delete_test_owner(self.owner)
        reminders.delete_test_owner(self.other)

    def test_create_restart_due_cancel_complete_and_owner_isolation(self):
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        ok, status, created = reminders.create_reminder(self.owner, "Check integration", future, "UTC")
        self.assertTrue(ok)
        self.assertEqual("SCHEDULED", status)
        self.assertEqual("SCHEDULED", reminders.list_reminders(self.owner)[0].status)
        reloaded = importlib.reload(reminders)
        self.assertEqual(created.reminder_id, reloaded.list_reminders(self.owner)[0].reminder_id)
        # Due is state, not a delivery claim; the dashboard read path performs
        # the bounded transition while its process is active.
        reloaded.refresh_due(self.owner, now=created.due_at + 1)
        self.assertEqual("DUE", reloaded.list_reminders(self.owner)[0].status)
        self.assertTrue(reloaded.cancel_reminder(self.owner, created.reminder_id))
        self.assertEqual("CANCELLED", reloaded.list_reminders(self.owner)[0].status)
        ok, _status, second = reloaded.create_reminder(self.owner, "Complete integration", future, "UTC")
        self.assertTrue(ok)
        self.assertTrue(reloaded.complete_reminder(self.owner, second.reminder_id))
        rows = {r.reminder_id: r.status for r in reloaded.list_reminders(self.owner)}
        self.assertEqual("COMPLETED", rows[second.reminder_id])
        self.assertEqual((), reloaded.list_reminders(self.other))

    def test_timezone_and_invalid_input(self):
        local = reminders.parse_due_at("2030-01-01T09:00:00", "Asia/Kolkata")
        self.assertIsInstance(local, float)
        self.assertIsNone(reminders.parse_due_at("not-a-time", "UTC"))
        self.assertIsNone(reminders.parse_due_at("2030-01-01T09:00:00", "not/a-zone"))
        self.assertFalse(reminders.create_reminder(self.owner, "", "2030-01-01T09:00:00", "UTC")[0])

    def test_dashboard_reminder_controls_are_authenticated_client_actions(self):
        with open("dashboard/static/js/app.js", encoding="utf-8") as source:
            script = source.read()
        self.assertIn('"/api/reminders/" + encodeURIComponent(reminderId) + "/" + action', script)
        self.assertIn('"X-DOOM-CSRF":meta.csrf', script)
        self.assertIn('window.setInterval', script)
        self.assertIn('"Complete", "complete"', script)
        self.assertIn('"Cancel", "cancel"', script)


if __name__ == "__main__":
    unittest.main()

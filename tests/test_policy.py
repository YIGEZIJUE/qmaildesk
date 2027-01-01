from __future__ import annotations

import unittest

from qmaildesk.policy import AutoLockDecision, decide_auto_lock, decide_auto_refresh


class PolicyTests(unittest.TestCase):
    def test_auto_refresh_requires_active_idle_view(self):
        base = {
            "has_account": True,
            "has_folder": True,
            "portable_locked": False,
            "has_dialog": False,
            "page_loading": False,
            "message_op": False,
        }
        self.assertTrue(decide_auto_refresh(**base))
        self.assertFalse(decide_auto_refresh(**{**base, "page_loading": True}))
        self.assertFalse(decide_auto_refresh(**{**base, "message_op": True}))
        self.assertFalse(decide_auto_refresh(**{**base, "portable_locked": True}))
        self.assertFalse(decide_auto_refresh(**{**base, "has_account": False}))

    def test_auto_lock_decisions(self):
        base = {
            "portable": True,
            "portable_locked": False,
            "vault_unlocked": True,
            "has_account": True,
            "has_dialog": False,
            "has_composers": False,
            "auto_lock_minutes": 10,
            "idle_seconds": 601,
        }
        self.assertEqual(decide_auto_lock(**base), AutoLockDecision.LOCK)
        self.assertEqual(
            decide_auto_lock(**{**base, "has_composers": True}),
            AutoLockDecision.RESET_ACTIVITY,
        )
        self.assertEqual(
            decide_auto_lock(**{**base, "portable_locked": True}),
            AutoLockDecision.SKIP,
        )
        self.assertEqual(
            decide_auto_lock(**{**base, "auto_lock_minutes": 0}),
            AutoLockDecision.SKIP,
        )


if __name__ == "__main__":
    unittest.main()

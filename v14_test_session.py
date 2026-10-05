"""V14.1 test support: an authenticated owner session for dashboard/IDE route tests.

Protected routes require the owner session cookie, an allowed Origin and (for state
changes) the session CSRF token. Suites that exercise other contracts of those routes use
this helper to call them as the owner. The session row is served by a patched store;
nothing touches the real ASK session table.
"""

import time
from unittest.mock import patch

ORIGIN = "http://localhost:8000"
RAW_TOKEN = "v14-test-owner-session"
CSRF_TOKEN = "v14-test-owner-csrf"


def owner_session(testcase, owner="sujal"):
    """Start a patched owner session for ``testcase``; returns (cookies, headers)."""
    import dashboard.ask_session as ask_session
    row = {"owner_id": owner, "session_id_hash": ask_session.hash_session_token(RAW_TOKEN), "csrf_token": CSRF_TOKEN,
           "expires_at": time.time() + 3600, "revoked_at": None}
    p = patch.object(ask_session.proactive_store, "get_ask_session",
                     side_effect=lambda h: row if h == row["session_id_hash"] else None)
    p.start()
    testcase.addCleanup(p.stop)
    return {ask_session.COOKIE_NAME: RAW_TOKEN}, {"Origin": ORIGIN, "X-DOOM-CSRF": CSRF_TOKEN}

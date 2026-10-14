"""Focused V14.19 durable conversation privacy and multilingual retrieval tests."""
from __future__ import annotations

import asyncio
import importlib
import unittest
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient

from core.v14.request_triage import Triage, TriageKind
from orchestration.conversation import durable_history as history


class PersistentConversationTests(unittest.TestCase):
    def test_private_history_routes_are_not_public(self):
        import dashboard.server as dash
        client = TestClient(dash.app, base_url="http://localhost:8000")
        response = client.post("/api/conversation/private", headers={"Origin": "http://localhost:8000"}, json={"goal": "hello"})
        self.assertEqual(401, response.status_code)

    def test_memory_mode_reports_temporary_without_session_and_private_with_verified_session(self):
        """The compact UI status has a server-verifiable source, not an ASK label."""
        import dashboard.server as dash
        client = TestClient(dash.app, base_url="http://localhost:8000")
        temporary = client.get("/api/conversation/mode")
        self.assertEqual(200, temporary.status_code)
        self.assertEqual({"ok": True, "mode": "temporary", "private_available": False}, temporary.json())
        with patch.object(dash, "_load_owner_session", return_value={"owner_id": "owner-a"}):
            private = client.get("/api/conversation/mode")
        self.assertEqual(200, private.status_code)
        self.assertEqual("private", private.json()["mode"])
        self.assertTrue(private.json()["private_available"])

    def test_public_refresh_key_is_tab_scoped_and_indicator_uses_server_mode(self):
        """A refresh keeps only temporary tab context; it cannot become private history."""
        with open("dashboard/static/js/app.js", encoding="utf-8") as source:
            script = source.read()
        self.assertIn('sessionStorage.getItem(key)', script)
        self.assertIn('fetchSameOrigin("/api/conversation/mode")', script)
        self.assertIn('"Private Memory Active"', script)
        self.assertIn('"Temporary Chat"', script)

    def test_private_transcript_survives_repository_reload(self):
        """A process/module restart must reload the owner-scoped durable turn."""
        owner = "v1419-restart-" + uuid.uuid4().hex[:16]
        try:
            self.assertTrue(history.record_exchange(
                owner, "Restart recovery phrase is amber monsoon.", "Recorded for this conversation.",
                channel="dashboard_text", thread_id="default",
            ))
            reloaded = importlib.reload(history)
            recovered = reloaded.context_for(owner, "What phrase did I tell you?", thread_id="default")
            self.assertTrue(any("amber monsoon" in row.user_text for row in recovered))
        finally:
            history.delete_all(owner)

    def test_durable_voice_and_private_text_share_only_the_same_owner_thread(self):
        """The common default thread is durable across channels, never owners."""
        owner_a = "v1419-cross-a-" + uuid.uuid4().hex[:12]
        owner_b = "v1419-cross-b-" + uuid.uuid4().hex[:12]
        try:
            self.assertTrue(history.record_exchange(
                owner_a, "Voice phrase is monsoon lantern.", "I will retain it in this conversation.",
                channel="voice", language="en", thread_id="default"))
            self.assertTrue(history.record_exchange(
                owner_b, "Other owner phrase is private cedar.", "Recorded.",
                channel="dashboard_text", language="en", thread_id="default"))
            a_rows = history.context_for(owner_a, "What voice phrase did I say?", thread_id="default")
            b_rows = history.context_for(owner_b, "What phrase did I say?", thread_id="default")
            self.assertTrue(any("monsoon lantern" in row.user_text for row in a_rows))
            self.assertFalse(any("private cedar" in row.user_text for row in a_rows))
            self.assertTrue(any("private cedar" in row.user_text for row in b_rows))
        finally:
            history.delete_all(owner_a)
            history.delete_all(owner_b)

    def test_thread_listing_and_lexical_search_are_owner_scoped_and_bounded(self):
        owner = "v1419-thread-" + uuid.uuid4().hex[:16]
        other = "v1419-thread-other-" + uuid.uuid4().hex[:12]
        try:
            self.assertTrue(history.record_exchange(owner, "Search phrase is solar ember.", "Recorded.",
                                                    channel="dashboard_text", thread_id="research"))
            self.assertTrue(history.record_exchange(owner, "Default thread note.", "Recorded.",
                                                    channel="voice", thread_id="default"))
            self.assertTrue(history.record_exchange(other, "Other owner solar ember.", "Recorded.",
                                                    channel="dashboard_text", thread_id="research"))
            threads = history.list_threads(owner)
            self.assertEqual({"default", "research"}, {row.thread_id for row in threads})
            hits = history.search_exchanges(owner, "solar ember", thread_id="research", limit=5)
            self.assertEqual(1, len(hits))
            self.assertIn("Search phrase", hits[0].user_text)
        finally:
            history.delete_all(owner)
            history.delete_all(other)

    def test_unicode_lexical_retrieval_and_recent_context_are_bounded(self):
        rows = tuple(
            history.DurableExchange(str(i), user, answer, "mr", float(i))
            for i, (user, answer) in enumerate((
                ("माझा आवडता रंग हिरवा आहे", "मी ते लक्षात ठेवले आहे."),
                ("What is recursion?", "A function can call itself."),
                ("मी उद्या पुन्हा विचारेन", "ठीक आहे."),
                ("Hinglish mein explain karo", "ज़रूर, simple explanation देता हूँ."),
                ("नवीन विषय", "उत्तर"),
            ), start=1)
        )
        with patch.object(history, "_load_exchanges", return_value=rows):
            found = history.context_for("owner-a", "माझा आवडता रंग काय आहे?")
        self.assertLessEqual(len(found), history.MAX_RECENT_EXCHANGES + history.MAX_RELEVANT_EXCHANGES)
        self.assertTrue(any("हिरवा" in row.user_text for row in found))

    def test_public_owner_can_never_query_durable_history(self):
        with patch.object(history, "_load_exchanges") as load:
            self.assertEqual((), history.context_for("public_converse", "what did I say"))
        load.assert_not_called()

    def test_voice_postcondition_writes_transcript_but_not_personal_fact(self):
        from core.commands import _ensure_voice_conversation_turn
        identity = type("Identity", (), {"owner_id": "owner-a", "session_id": "voice-session"})()
        with patch("orchestration.conversation.durable_history.record_exchange", return_value=True) as persist, \
                patch("orchestration.conversation.context.get_conversation_turns", return_value=()), \
                patch("orchestration.conversation.context.record_conversation_turn"):
            _ensure_voice_conversation_turn(identity, "नमस्कार", "नमस्कार!", "mr")
        persist.assert_called_once_with("owner-a", "नमस्कार", "नमस्कार!", channel="voice", language="mr")

    def test_private_route_derives_owner_from_session_and_persists_only_conversation(self):
        import dashboard.server as dash
        body = dash.PrivateConversationRequest(goal="माझा रंग हिरवा आहे", language="mr")
        result = Triage(TriageKind.CONVERSATION, "छान.", "CONVERSATION")
        with patch.object(dash, "session_of", return_value={"owner_id": "owner-a"}), \
                patch("core.v14.request_triage.triage", return_value=result), \
                patch("orchestration.conversation.durable_history.record_exchange", return_value=True) as persist:
            response = asyncio.run(dash.private_conversation(object(), body))
        self.assertTrue(response["transcript_persisted"])
        persist.assert_called_once()
        self.assertEqual("owner-a", persist.call_args.args[0])

    def test_private_route_scopes_selected_response_language_to_one_request(self):
        import dashboard.server as dash
        from orchestration.conversation.respond import _RESPONSE_LANGUAGE_HINT
        observed = []

        def fake_triage(_goal, *, converse):
            observed.append(_RESPONSE_LANGUAGE_HINT.get())
            return Triage(TriageKind.CONVERSATION, "नमस्कार!", "CONVERSATION")

        body = dash.PrivateConversationRequest(goal="नमस्कार", language="mr")
        with patch.object(dash, "session_of", return_value={"owner_id": "owner-a"}), \
                patch("core.v14.request_triage.triage", side_effect=fake_triage), \
                patch("orchestration.conversation.durable_history.record_exchange", return_value=True):
            asyncio.run(dash.private_conversation(object(), body))
        self.assertEqual(["mr"], observed)
        self.assertEqual("", _RESPONSE_LANGUAGE_HINT.get())

    def test_private_route_scopes_selected_thread_to_one_request(self):
        """A custom thread may select context, but cannot bleed into a later request."""
        import dashboard.server as dash
        from orchestration.conversation.respond import _RESPONSE_THREAD_HINT
        observed = []

        def fake_triage(_goal, *, converse):
            observed.append(_RESPONSE_THREAD_HINT.get())
            return Triage(TriageKind.CONVERSATION, "Recorded.", "CONVERSATION")

        body = dash.PrivateConversationRequest(goal="continue", thread_id="research")
        with patch.object(dash, "session_of", return_value={"owner_id": "owner-a"}), \
                patch("core.v14.request_triage.triage", side_effect=fake_triage), \
                patch("orchestration.conversation.durable_history.record_exchange", return_value=True):
            asyncio.run(dash.private_conversation(object(), body))
        self.assertEqual(["research"], observed)
        self.assertEqual("default", _RESPONSE_THREAD_HINT.get())

    def test_natural_reminder_list_is_authenticated_read_only_and_relative_time_is_not_guessed(self):
        import dashboard.server as dash
        from orchestration.reminders import Reminder
        with patch.object(dash, "session_of", return_value={"owner_id": "owner-a"}), \
                patch("orchestration.reminders.list_reminders", return_value=(
                    Reminder("rem_test", "Review report", 0.0, "UTC", "SCHEDULED", 0.0, 0.0),)):
            listed = asyncio.run(dash.private_conversation(
                object(), dash.PrivateConversationRequest(goal="Show my reminders")))
            ambiguous = asyncio.run(dash.private_conversation(
                object(), dash.PrivateConversationRequest(goal="Remind me tomorrow at 9 AM to review my code")))
        self.assertEqual("REMINDER_LIST", listed["status"])
        self.assertIn("Review report", listed["response"])
        self.assertEqual("REMINDER_CLARIFICATION", ambiguous["status"])
        self.assertFalse(ambiguous["transcript_persisted"])

    def test_delete_all_requires_exact_phrase_and_is_owner_scoped(self):
        import dashboard.server as dash
        with patch.object(dash, "session_of", return_value={"owner_id": "owner-a"}), \
                patch("orchestration.conversation.durable_history.delete_all", return_value=4) as delete_all, \
                patch("orchestration.conversation.durable_history.delete_thread", return_value=2) as delete_thread:
            ordinary = asyncio.run(dash.private_conversation_delete(object(), dash.ConversationDeleteRequest()))
            all_rows = asyncio.run(dash.private_conversation_delete(object(), dash.ConversationDeleteRequest(
                confirmation="DELETE ALL DOOM CONVERSATION HISTORY")))
        self.assertEqual(2, ordinary["deleted_turns"])
        self.assertEqual(4, all_rows["deleted_turns"])
        delete_thread.assert_called_once_with("owner-a", thread_id="default")
        delete_all.assert_called_once_with("owner-a")

    def test_authenticated_explicit_memory_list_search_and_forget_are_owner_scoped(self):
        """Explicit facts remain separate from transcripts and require the session owner."""
        import dashboard.server as dash
        from orchestration.conversation import personal_memory
        personal_memory.use_test_personal_memory_store(True)
        personal_memory.reset_personal_memory_for_tests()
        try:
            ok, _, _ = personal_memory.save_personal_memory(
                "owner-a", "Remember that my preferred editor theme is emerald.")
            self.assertTrue(ok)
            with patch.object(dash, "session_of", return_value={"owner_id": "owner-a"}):
                listed = asyncio.run(dash.private_personal_memories(object()))
                self.assertEqual(1, len(listed["memories"]))
                key = listed["memories"][0]["fact_key"]
                searched = asyncio.run(dash.private_personal_memories(object(), query="editor theme"))
                self.assertEqual(key, searched["memories"][0]["fact_key"])
                removed = asyncio.run(dash.private_personal_memory_forget(
                    object(), dash.PersonalMemoryForgetRequest(fact_key=key)))
            self.assertTrue(removed.body)
            self.assertEqual((), personal_memory.list_personal_memories("owner-a"))
            self.assertEqual((), personal_memory.list_personal_memories("owner-b"))
        finally:
            personal_memory.reset_personal_memory_for_tests()
            personal_memory.use_test_personal_memory_store(False)

    def test_authenticated_explicit_memory_save_is_owner_scoped_and_rejects_sensitive_content(self):
        import dashboard.server as dash
        from orchestration.conversation import personal_memory
        personal_memory.use_test_personal_memory_store(True)
        personal_memory.reset_personal_memory_for_tests()
        try:
            with patch.object(dash, "session_of", return_value={"owner_id": "owner-a"}):
                saved = asyncio.run(dash.private_personal_memory_save(
                    object(), dash.PersonalMemorySaveRequest(content="my preferred editor theme is emerald")))
                rejected = asyncio.run(dash.private_personal_memory_save(
                    object(), dash.PersonalMemorySaveRequest(content="my password is never-store-this")))
            self.assertEqual(200, saved.status_code)
            self.assertTrue(b'"ok":true' in saved.body)
            self.assertEqual(400, rejected.status_code)
            self.assertIn(b"SENSITIVE_REJECTED", rejected.body)
            self.assertEqual(1, len(personal_memory.list_personal_memories("owner-a")))
            self.assertEqual((), personal_memory.list_personal_memories("owner-b"))
        finally:
            personal_memory.reset_personal_memory_for_tests()
            personal_memory.use_test_personal_memory_store(False)

    def test_private_conversation_returns_verified_direct_saved_fact_without_model_guessing(self):
        import dashboard.server as dash
        from orchestration.conversation import personal_memory
        personal_memory.use_test_personal_memory_store(True)
        personal_memory.reset_personal_memory_for_tests()
        try:
            self.assertTrue(personal_memory.save_personal_memory(
                "owner-a", "Remember that my favorite color is amber.")[0])
            with patch.object(dash, "session_of", return_value={"owner_id": "owner-a"}), \
                    patch("orchestration.conversation.durable_history.record_exchange", return_value=True), \
                    patch("core.v14.request_triage.triage") as triage:
                response = asyncio.run(dash.private_conversation(
                    object(), dash.PrivateConversationRequest(goal="What is my favorite color?")))
            self.assertEqual("MEMORY_READ", response["kind"])
            self.assertIn("amber", response["response"].lower())
            triage.assert_not_called()
        finally:
            personal_memory.reset_personal_memory_for_tests()
            personal_memory.use_test_personal_memory_store(False)

    def test_allowlisted_explicit_preferences_apply_without_overriding_manual_language(self):
        from orchestration.conversation import personal_memory
        from orchestration.conversation.respond import _personalization_instruction, reset_response_language_hint, set_response_language_hint
        personal_memory.use_test_personal_memory_store(True)
        personal_memory.reset_personal_memory_for_tests()
        try:
            for fact in (
                "Remember that my preferred reply language is Marathi.",
                "Remember that my preferred response length is concise.",
                "Remember that my preferred conversational style is direct.",
                "Remember that arbitrary notes must not become preferences.",
            ):
                self.assertTrue(personal_memory.save_personal_memory("owner-a", fact)[0])
            prefs = personal_memory.conversation_preferences("owner-a")
            self.assertEqual({"reply_language": "mr", "response_length": "concise", "conversation_style": "direct"}, prefs)
            prompt = _personalization_instruction("owner-a", "Explain recursion")
            self.assertIn("Reply in Marathi", prompt)
            self.assertIn("concise", prompt)
            self.assertIn("direct", prompt)
            token = set_response_language_hint("en")
            try:
                overridden = _personalization_instruction("owner-a", "Explain recursion")
            finally:
                reset_response_language_hint(token)
            self.assertIn("Reply in English", overridden)
            self.assertEqual({}, personal_memory.conversation_preferences("owner-b"))
            self.assertEqual({}, personal_memory.conversation_preferences("public_converse"))
        finally:
            personal_memory.reset_personal_memory_for_tests()
            personal_memory.use_test_personal_memory_store(False)

    def test_personal_memory_routes_are_session_gated(self):
        import dashboard.server as dash
        client = TestClient(dash.app, base_url="http://localhost:8000")
        self.assertEqual(401, client.get("/api/conversation/memories").status_code)
        self.assertEqual(401, client.get("/api/conversation/preferences").status_code)
        self.assertIn(client.post(
            "/api/conversation/memories/save",
            headers={"Origin": "http://localhost:8000"}, json={"content": "my preferred reply language is Marathi"},
        ).status_code, (401, 403))
        self.assertIn(client.post(
            "/api/conversation/memories/forget",
            headers={"Origin": "http://localhost:8000"}, json={"fact_key": "x"},
        ).status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()

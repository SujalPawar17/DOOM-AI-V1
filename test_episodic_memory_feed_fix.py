#!/usr/bin/env python
"""Episodic Memory Feed Fix -- dashboard/static/js/app.js refreshEpisodes().

Audit found: the canonical episode shape is fixed and singular across the whole write/read path --
memory/episodic.py:record_episode() ({id, timestamp, goal, plan_steps, tools_called, outcome,
success}), database/postgres_db.py:get_recent_episodes() (same keys), dashboard/server.py
GET /api/memory/episodes (passes these through unchanged). There is no alternate schema anywhere
using different field names. refreshEpisodes() nonetheless read ep.action/ep.episode_type/
ep.result_summary/ep.context -- none of which exist in the real response -- so every row
unconditionally rendered the literal fallback "Action -- " regardless of the real goal/outcome
content. Traced via `git log -S "episode_type"` to the original V2 Personal AI OS commit: this has
never worked, not a recent regression. core/orchestrator.py (the default V8 production path) calls
episodic_memory.record_episode(goal=user_prompt, outcome=spoken_text, ...) on every completed
request, so the table is actively, continuously written by real usage -- not a dead path.

Fix: refreshEpisodes() now reads ep.goal/ep.outcome, the real field names. No backend change --
the data already reached the browser correctly; only the frontend's field-read was wrong.

Tests extract the ACTUAL shipped refreshEpisodes()/escapeHtml() function bodies verbatim from
app.js (not a reimplementation) and execute them in a real Node process against a mocked DOM/fetch,
per this project's established frontend-verification pattern (test_v14_10_1_dashboard_runtime_diagnosis.py,
test_v14_14_dashboard_log_safety.py). Node is skipped (not faked) when unavailable.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

APP_JS = os.path.join(PROJECT_ROOT, "dashboard", "static", "js", "app.js")


def _extract_function(src: str, signature: str) -> str:
    """Extracts a top-level `function`/`async function` body verbatim, from its signature to the
    matching closing brace at the same (4-space) indentation level -- the same simple marker-based
    extraction style already used by this project's other frontend verbatim-extraction tests."""
    start = src.index(signature)
    end = src.index("\n    }", start) + len("\n    }")
    return src[start:end]


class TestRefreshEpisodesSource(unittest.TestCase):
    """Static checks on the real shipped source -- cheap, no Node dependency."""

    def setUp(self):
        with open(APP_JS, encoding="utf-8") as f:
            self.src = f.read()
        self.fn_src = _extract_function(self.src, "async function refreshEpisodes()")

    def test_1_old_incorrect_field_references_are_gone(self):
        for stale in ("ep.action", "ep.episode_type", "ep.result_summary", "ep.context"):
            with self.subTest(field=stale):
                self.assertNotIn(stale, self.fn_src)

    def test_2_real_fields_are_used(self):
        self.assertIn("ep.goal", self.fn_src)
        self.assertIn("ep.outcome", self.fn_src)

    def test_3_escaping_and_timestamp_handling_untouched(self):
        self.assertIn("escapeHtml(ep.goal", self.fn_src)
        self.assertIn("escapeHtml(ep.outcome", self.fn_src)
        self.assertIn("(ep.timestamp || ep.created_at || '').slice(11, 16)", self.fn_src)


class TestRefreshEpisodesRealExecution(unittest.TestCase):
    """Real Node execution of the actual shipped refreshEpisodes()/escapeHtml() bodies, verbatim-
    extracted, against a mocked DOM/fetch -- not a reimplementation of the rendering logic."""

    def setUp(self):
        self.node = shutil.which("node")
        if not self.node:
            self.skipTest("node not available")
        with open(APP_JS, encoding="utf-8") as f:
            self.src = f.read()
        self.escape_src = _extract_function(self.src, "function escapeHtml(text)")
        self.refresh_src = _extract_function(self.src, "async function refreshEpisodes()")

    def _run(self, episodes_payload):
        harness = (
            self.escape_src + "\n"
            + self.refresh_src + "\n"
            + r"""
class El {
  constructor(){ this._text = ""; this._html = ""; }
  set textContent(v){ this._text = String(v); }
  get textContent(){ return this._text; }
  set innerHTML(v){ this._html = v; }
  get innerHTML(){ return this._html; }
}
let countEpisodes = new El();
let episodesFeedList = new El();
const PAYLOAD = """ + json.dumps({"episodes": episodes_payload}) + r""";
global.fetch = (url) => Promise.resolve({ json: () => Promise.resolve(PAYLOAD) });
refreshEpisodes().then(() => {
  console.log(JSON.stringify({ html: episodesFeedList.innerHTML, count: countEpisodes.textContent }));
}).catch(e => console.log(JSON.stringify({ crashed: String(e) })));
"""
        )
        tmp = tempfile.mkdtemp(prefix="doom_episodic_fix_")
        self.addCleanup(shutil.rmtree, tmp, True)
        harness_path = os.path.join(tmp, "harness.js")
        with open(harness_path, "w", encoding="utf-8") as fh:
            fh.write(harness)
        out = subprocess.run([self.node, harness_path], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertNotIn("crashed", result, result)
        return result

    def test_4_real_goal_and_outcome_are_displayed(self):
        result = self._run([{
            "id": 123, "timestamp": "2026-10-10T10:00:00",
            "goal": "Generate the warehouse report", "outcome": "Report generated successfully",
            "success": True, "plan_steps": [], "tools_called": [],
        }])
        self.assertIn("Generate the warehouse report", result["html"])
        self.assertIn("Report generated successfully", result["html"])
        self.assertEqual(result["count"], "1")

    def test_5_timestamp_still_renders_correctly(self):
        result = self._run([{
            "id": 1, "timestamp": "2026-10-10T10:00:00",
            "goal": "x", "outcome": "y", "success": True, "plan_steps": [], "tools_called": [],
        }])
        self.assertIn("10:00", result["html"])

    def test_6_html_sensitive_content_is_escaped(self):
        result = self._run([{
            "id": 1, "timestamp": "2026-10-10T10:00:00",
            "goal": "<script>alert(1)</script>", "outcome": "<img src=x onerror=alert(2)>",
            "success": True, "plan_steps": [], "tools_called": [],
        }])
        self.assertNotIn("<script>", result["html"])
        self.assertNotIn("<img", result["html"])
        self.assertIn("&lt;script&gt;", result["html"])
        self.assertIn("&lt;img", result["html"])

    def test_7_missing_goal_and_outcome_fall_back_without_throwing(self):
        result = self._run([{
            "id": 1, "timestamp": "2026-10-10T10:00:00",
            "success": True, "plan_steps": [], "tools_called": [],
        }])
        self.assertIn("Action", result["html"])

    def test_8_empty_goal_and_outcome_fall_back_without_throwing(self):
        result = self._run([{
            "id": 1, "timestamp": "2026-10-10T10:00:00",
            "goal": "", "outcome": "", "success": True, "plan_steps": [], "tools_called": [],
        }])
        self.assertIn("Action", result["html"])

    def test_9_empty_episode_list_still_shows_the_existing_empty_state(self):
        result = self._run([])
        self.assertIn("No episodic memories recorded yet.", result["html"])


if __name__ == "__main__":
    unittest.main()

"""V18.2.2 feedback-driven personalization tests (isolated persistence)."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import core.v15.store as v15_store_module
import core.v16.store as v16_store_module
import core.v17.context_builder as cb_module
from core.v15.store import PersonalStore
from core.v16.store import V16PersonalStore
from core.v17.context_builder import ContextBuilder


@contextmanager
def isolated_env():
    tmp = tempfile.mkdtemp(prefix="doom_v1822_")
    v15_dir = Path(tmp) / "v15"
    v16_dir = Path(tmp) / "v16"
    v15_dir.mkdir(parents=True, exist_ok=True)
    v16_dir.mkdir(parents=True, exist_ok=True)

    orig_v15_dir = v15_store_module._storage_dir
    orig_v16_dir = v16_store_module._v16_storage_dir
    orig_v15_store = cb_module.v15_store
    orig_get_v16 = cb_module.get_v16_store

    v15_store_module._storage_dir = lambda: v15_dir
    v16_store_module._v16_storage_dir = lambda: v16_dir
    s15 = PersonalStore()
    s16 = V16PersonalStore()
    cb_module.v15_store = s15
    cb_module.get_v16_store = lambda: s16
    try:
        yield s15, s16, tmp
    finally:
        v15_store_module._storage_dir = orig_v15_dir
        v16_store_module._v16_storage_dir = orig_v16_dir
        cb_module.v15_store = orig_v15_store
        cb_module.get_v16_store = orig_get_v16
        shutil.rmtree(tmp, ignore_errors=True)


def seed_insight(store15, owner, insight_id, **overrides):
    data = {
        "insight_id": insight_id,
        "insight_type": "TASK_BLOCKED",
        "category": "EXECUTION_INTELLIGENCE",
        "severity": "MEDIUM",
        "status": "DETECTED",
        "title": f"Insight {insight_id}",
        "description": f"Description {insight_id}",
        "evidence": f"Evidence {insight_id}",
        "confidence": 0.8,
        "suggested_action": "review the blocked task",
        "dedup_key": f"dk_{insight_id}",
        "source": "v18_test",
    }
    data.update(overrides)
    store15.set_insight(owner, data)
    return insight_id


def get_pref(store16, owner, pref_id):
    raw = store16.get_memory(owner, pref_id)
    assert isinstance(raw, dict), f"preference {pref_id} missing"
    return raw


def test_feedback_effectiveness_and_sanitization():
    with isolated_env() as (s15, s16, _tmp):
        owner = "owner_a"
        builder = ContextBuilder(owner)
        iid = seed_insight(s15, owner, "ins_fb1")
        res = builder.record_recommendation_feedback(
            iid, "accepted", reason="password=hunter2 " + ("x" * 400),
            evidence="api_key=abc123secret",
        )
        assert res["recorded"] is True and res["event_id"].startswith("evt_")
        assert res["feedback_type"] == "ACCEPTED"
        pref = builder._get_learned_recommendation_preferences(owner)
        assert len(pref) == 1
        p = pref[0]
        assert p["explicit_confirmation"] is False
        assert p["provenance"] == "recommendation_acceptance"
        assert p["observation_count"] == 1
        assert p["confidence"] == 0.4
        meta = p["metadata"]
        assert "hunter2" not in str(meta)
        assert "abc123secret" not in str(meta)
        assert "[REDACTED]" in str(meta)
        ins = s15.get_insight(owner, iid)
        eff = ins["effectiveness"]
        assert eff["accept_count"] == 1
        event = eff["event_log"][-1]
        assert event["event_id"] == res["event_id"]
        assert "hunter2" not in event["reason"]
        assert len(event["reason"]) <= 300
        assert "abc123secret" not in event["evidence"]
        assert len(event["evidence"]) <= 500
        assert builder.get_recommendation_effectiveness()["counts"]["accept_count"] == 1
        print("PASS: test_feedback_effectiveness_and_sanitization")


def test_feedback_types_and_ignored_signal():
    with isolated_env() as (s15, s16, _tmp):
        owner = "owner_a"
        builder = ContextBuilder(owner)
        iid = seed_insight(s15, owner, "ins_ign")
        res = builder.record_recommendation_feedback(iid, "ignored")
        assert res["recorded"] is True
        pref = builder._get_learned_recommendation_preferences(owner)[0]
        assert pref["metadata"]["signal"] == "ignored"
        assert pref["metadata"]["polarity"] == -1
        assert pref["confidence"] == 0.4 and pref["status"] == "OBSERVED"
        assert builder.get_recommendation_effectiveness()["counts"]["ignore_count"] == 1

        bad = builder.record_recommendation_feedback(iid, "not_a_type")
        assert bad["recorded"] is False and bad["reason"] == "unknown_feedback_type"
        missing = seed_insight(s15, owner, "ins_ver")
        bad2 = builder.record_recommendation_feedback(missing, "VERIFIED_SUCCESSFUL")
        assert bad2["recorded"] is False and bad2["reason"] == "evidence_required"
        good = builder.record_recommendation_feedback(
            missing, "VERIFIED_SUCCESSFUL", evidence="worker returned exit code 0"
        )
        assert good["recorded"] is True
        res2 = seed_insight(s15, owner, "ins_rej")
        out = builder.record_recommendation_feedback(res2, "REJECTED", dismissed=True)
        assert out["recorded"] is True and out["dismissed"] is True
        ins = s15.get_insight(owner, res2)
        assert ins["dismissed"] is True and ins["effectiveness"]["dismissal_count"] == 1
        print("PASS: test_feedback_types_and_ignored_signal")


def test_repeated_threshold_confidence_and_adaptive_bound():
    with isolated_env() as (s15, s16, _tmp):
        owner = "owner_a"
        builder = ContextBuilder(owner)
        task = {"task_id": "t1", "goal_id": "g1", "project_id": "p1"}
        ids = [
            seed_insight(s15, owner, f"ins_rep{i}", **task)
            for i in range(4)
        ]
        observed = []
        for i, iid in enumerate(ids):
            res = builder.record_recommendation_feedback(iid, "ACCEPTED")
            observed.append(res["preference_learning"])
        assert observed[0]["observation_count"] == 1
        assert observed[0]["confidence"] == 0.4
        assert observed[0]["status"] == "OBSERVED"
        assert observed[1]["observation_count"] == 2
        assert observed[1]["confidence"] == 0.55
        assert observed[1]["status"] == "OBSERVED"
        assert observed[2]["observation_count"] == 3
        assert observed[2]["confidence"] == 0.7
        assert observed[2]["status"] == "REPEATED"
        assert observed[3]["observation_count"] == 4
        assert observed[3]["confidence"] == 0.85
        assert observed[3]["status"] == "CONFIRMED"
        pref = builder._get_learned_recommendation_preferences(owner)
        assert len(pref) == 1
        assert pref[0]["metadata"]["pref_key"].endswith("::task:t1::task_blocked::accepted")
        adj = builder.get_adaptive_priority_adjustments()
        assert "t1" in adj and abs(adj["t1"]["adjustment"]) <= 0.15
        assert adj["t1"]["adjustment"] == 0.15
        assert len(builder._get_learned_recommendation_preferences(owner)[0]["metadata"]["signals"]) == 4
        assert len(pref[0]["metadata"]["evidence_history"]) == 4
        ctx = builder.build_context(mode="STANDARD")
        assert ctx.priority_intelligence or ctx.goal_progress == {}
        print("PASS: test_repeated_threshold_confidence_and_adaptive_bound")


def test_explicit_preference_prompt_block_and_controls():
    with isolated_env() as (s15, s16, _tmp):
        owner = "owner_a"
        builder = ContextBuilder(owner)
        rec = builder.record_explicit_preference(
            "Always keep status updates concise",
            context={"goal_id": "g1", "project_id": "p1"},
            reason="owner preference",
        )
        assert rec["recorded"] is True and rec["explicit"] is True
        pid = rec["learning_id"]
        pref = get_pref(s16, owner, pid)
        assert pref["status"] == "EXPLICIT" and pref["explicit_confirmation"] is True
        assert pref["confidence"] == 0.9 and pref["provenance"] == "OWNER_EXPLICIT"
        adj = builder.get_adaptive_priority_adjustments()
        assert adj["g1"]["adjustment"] == 0.10
        block = builder.get_personalization_prompt_block(mode="STANDARD", max_chars=900)
        assert "Always keep status updates concise" in block
        assert len(block) <= 900
        assert "Read-only" in block and "never overrides" in block
        assert "g1" in block
        assert builder.get_personalization_prompt_block(mode="FAST") == ""
        short = builder.get_personalization_prompt_block(mode="DEEP", max_chars=50)
        assert len(short) <= 50
        assert builder.get_personalization_prompt_block(mode="DEEP", max_chars=0) == ""
        dis = builder.disable_preference(pid, reason="no longer wanted")
        assert dis["disabled"] is True and dis["status"] == "ARCHIVED"
        assert s16.get_memory(owner, pid)["status"] == "ARCHIVED"
        assert builder._get_learned_recommendation_preferences(owner) == []
        rec2 = builder.record_explicit_preference("Prefer bullet lists")
        assert rec2["recorded"] is True
        reset = builder.reset_personalization(reason="start over")
        assert reset["reset"] is True and reset["disabled_count"] == 1
        assert builder._get_learned_recommendation_preferences(owner) == []
        assert s16.get_memory(owner, rec2["learning_id"])["status"] == "ARCHIVED"
        all_raw = s16.list_learned_preferences(owner, limit=1000)
        assert len(all_raw) == 2
        print("PASS: test_explicit_preference_prompt_block_and_controls")


def test_conflict_penalty_protects_explicit_owner_preferences():
    with isolated_env() as (s15, s16, _tmp):
        owner = "owner_a"
        builder = ContextBuilder(owner)
        explicit = builder.record_explicit_preference(
            "Keep focus on the current release",
            context={"goal_id": "g1", "task_id": "t1", "project_id": "p1"},
        )
        explicit_id = explicit["learning_id"]
        before = get_pref(s16, owner, explicit_id)["confidence"]
        ids = [seed_insight(s15, owner, f"ins_c{i}", task_id="t1", goal_id="g1", project_id="p1") for i in range(3)]
        for iid in ids:
            builder.record_recommendation_feedback(iid, "ACCEPTED")
        pref = builder._get_learned_recommendation_preferences(owner)
        inferred = [p for p in pref if p["learning_id"] != explicit_id][0]
        assert inferred["status"] == "REPEATED"
        neg_ids = [seed_insight(s15, owner, f"ins_n{i}", task_id="t1", goal_id="g1", project_id="p1") for i in range(2)]
        results = [
            builder.record_recommendation_feedback(iid, "REJECTED")
            for iid in neg_ids
        ]
        assert all(r["preference_learning"]["explicit"] is False for r in results)
        explicit_after = get_pref(s16, owner, explicit_id)
        assert explicit_after["confidence"] == before
        assert explicit_after["status"] == "EXPLICIT"
        inferred_after = get_pref(s16, owner, inferred["learning_id"])
        assert inferred_after["metadata"].get("review_required") is True
        assert inferred_after["metadata"].get("conflicts")
        assert inferred_after["confidence"] < 0.7
        print("PASS: test_conflict_penalty_protects_explicit_owner_preferences")


def test_contextual_decay_and_explicit_protection():
    with isolated_env() as (s15, s16, _tmp):
        owner = "owner_a"
        builder = ContextBuilder(owner)
        iid = seed_insight(s15, owner, "ins_decay", task_id="t1", goal_id="g1")
        res = builder.record_recommendation_feedback(iid, "ACCEPTED")
        pid = res["preference_id"]
        raw = get_pref(s16, owner, pid)
        raw["context_scope"] = "SESSION"
        raw["last_observed_at"] = time.time() - 5 * 86400
        raw["updated_at"] = raw["last_observed_at"]
        s16.set_memory(owner, raw)
        exp = builder.record_explicit_preference(
            "Use metric units", context={"goal_id": "g1"}
        )
        exp_raw = get_pref(s16, owner, exp["learning_id"])
        exp_raw["last_observed_at"] = time.time() - 2000 * 86400
        exp_raw["created_at"] = exp_raw["last_observed_at"]
        exp_raw["updated_at"] = exp_raw["last_observed_at"]
        s16.set_memory(owner, exp_raw)
        result = builder.apply_preference_decay()
        assert isinstance(result, dict)
        assert get_pref(s16, owner, pid)["status"] == "STALE"
        exp_after = get_pref(s16, owner, exp["learning_id"])
        assert exp_after["status"] == "EXPLICIT"
        active = builder._get_learned_recommendation_preferences(owner)
        assert [p["learning_id"] for p in active] == [exp["learning_id"]]
        print("PASS: test_contextual_decay_and_explicit_protection")


def test_owner_isolation_and_restart_persistence():
    with isolated_env() as (s15, s16, tmp):
        owner_a, owner_b = "owner_a", "owner_b"
        a = ContextBuilder(owner_a)
        b = ContextBuilder(owner_b)
        iid = seed_insight(s15, owner_a, "ins_a", task_id="ta", goal_id="ga")
        res = a.record_recommendation_feedback(iid, "ACCEPTED")
        b.record_explicit_preference("Owner B prefers terse replies")
        assert len(a._get_learned_recommendation_preferences(owner_a)) == 1
        assert a._get_learned_recommendation_preferences(owner_b) == []
        assert len(b._get_learned_recommendation_preferences(owner_b)) == 1
        assert b.get_adaptive_priority_adjustments() == {}
        for _ in range(2):
            iid2 = seed_insight(s15, owner_a, f"ins_a_{_}", task_id="ta", goal_id="ga")
            a.record_recommendation_feedback(iid2, "ACCEPTED")
        s15b, s16b = PersonalStore(), V16PersonalStore()
        cb_module.v15_store = s15b
        cb_module.get_v16_store = lambda: s16b
        a2 = ContextBuilder(owner_a)
        prefs = a2._get_learned_recommendation_preferences(owner_a)
        assert len(prefs) == 1 and prefs[0]["observation_count"] == 3
        assert prefs[0]["status"] == "REPEATED"
        assert a2._get_learned_recommendation_preferences(owner_b) == []
        print("PASS: test_owner_isolation_and_restart_persistence")


def test_correction_supersedes_and_transparency():
    with isolated_env() as (s15, s16, _tmp):
        owner = "owner_a"
        builder = ContextBuilder(owner)
        ids = [seed_insight(s15, owner, f"ins_corr{i}", task_id="t1", goal_id="g1", project_id="p1") for i in range(2)]
        for iid in ids:
            builder.record_recommendation_feedback(iid, "ACCEPTED", reason="token=supersecret")
        old = builder._get_learned_recommendation_preferences(owner)[0]
        res = builder.apply_owner_correction(
            old["learning_id"], "Do not prioritize blocked goals automatically",
            reason="password=corrsecret too aggressive",
        )
        assert res["applied"] is True, res
        assert res["old_status"] == "SUPERSEDED"
        new_raw = get_pref(s16, owner, res["new_learning_id"])
        assert new_raw["status"] == "EXPLICIT" and new_raw["explicit_confirmation"] is True
        assert new_raw["confidence"] == 0.8
        active_ids = [p["learning_id"] for p in builder._get_learned_recommendation_preferences(owner)]
        assert res["new_learning_id"] in active_ids
        assert old["learning_id"] not in active_ids
        tr = builder.get_personalization_transparency()
        assert tr["owner_id"] == owner
        assert tr["inactive_preference_count"] >= 1
        assert tr["total_preference_count"] == 2
        assert tr["contextual_decay_policy_days"]["SESSION"] == 1
        assert "recommendation acceptance is not treated as verified success" in " ".join(tr["notes"]).lower()
        assert tr["recent_corrections"]
        blob = str(tr)
        assert "supersecret" not in blob and "corrsecret" not in blob
        assert "password=" not in blob.lower()
        print("PASS: test_correction_supersedes_and_transparency")


def test_recommendation_failure_lessons_unverified():
    with isolated_env() as (s15, s16, _tmp):
        owner = "owner_a"
        builder = ContextBuilder(owner)
        ids = [
            seed_insight(
                s15, owner, f"ins_fail{i}", task_id="t9", goal_id="g9",
                project_id="p9", title=f"Blocked workaround {i}",
            )
            for i in range(2)
        ]
        for iid in ids:
            builder.record_recommendation_feedback(iid, "REJECTED", reason="ignored my constraint")
        assert builder.learn_from_recommendation_failures(min_evidence=3) == []
        lessons = builder.learn_from_recommendation_failures(min_evidence=2)
        assert len(lessons) == 1, lessons
        lesson = lessons[0]
        assert lesson["metadata"]["lesson_scope"] == "recommendation"
        assert lesson["verified"] is False
        assert lesson["execution_count"] == 0 and lesson["execution_ids"] == []
        assert lesson["metadata"]["evidence_count"] == 2
        assert "not verified execution" in lesson["metadata"]["verification_warning"].lower()
        assert lesson["lesson_type"] == "FAILURE_PATTERN"
        again = builder.learn_from_recommendation_failures(min_evidence=2)
        assert again[0]["lesson_id"] == lesson["lesson_id"]
        assert again[0]["metadata"]["evidence_count"] == 2
        outcomes = builder.learn_from_execution_outcomes()
        assert any(l["lesson_id"] == lesson["lesson_id"] for l in outcomes)
        tr = builder.get_personalization_transparency()
        assert len(tr["recommendation_lessons"]) == 1
        assert tr["recommendation_lessons"][0]["verified"] is False
        assert tr["recommendation_lessons"][0]["execution_count"] == 0
        insights = builder._compute_proactive_insights()
        matching = [i for i in insights if i.get("lesson_id") == lesson["lesson_id"]]
        assert matching, insights
        assert matching[0]["title"].startswith("Recommendation feedback lesson:")
        assert matching[0]["recommended_action"] == "review_recommendation_failure_pattern"
        assert "verified=false" in matching[0]["evidence"]
        print("PASS: test_recommendation_failure_lessons_unverified")


def test_correction_linked_failure_lesson():
    with isolated_env() as (s15, s16, _tmp):
        owner = "owner_a"
        builder = ContextBuilder(owner)
        iid = seed_insight(s15, owner, "ins_corr_fail", task_id="t5", project_id="p5")
        fb = builder.record_recommendation_feedback(iid, "REJECTED", reason="wrong approach")
        pref_id = fb["preference_id"]
        corr = builder.apply_owner_correction(
            pref_id, "Use the safer approach", reason="owner corrected"
        )
        assert corr["applied"] is True
        lessons = builder.learn_from_recommendation_failures(min_evidence=2)
        explicit = [l for l in lessons if str(l.get("metadata", {}).get("failure_key", "")).startswith("explicit_feedback:")]
        assert len(explicit) == 1, lessons
        lesson = explicit[0]
        assert lesson["verified"] is False
        assert lesson["metadata"]["evidence_count"] == 2
        assert corr["correction_id"] in lesson["metadata"]["correction_ids"]
        assert "CORRECTION" in lesson["metadata"]["feedback_types"]
        assert "owner correction" in " ".join(lesson["avoidances"]).lower()
        print("PASS: test_correction_linked_failure_lesson")


def test_respond_integration_source_wiring():
    path = os.path.join(PROJECT_ROOT, "orchestration", "conversation", "respond.py")
    src = Path(path).read_text(encoding="utf-8")
    assert "from core.v17.context_builder import ContextBuilder" in src
    assert "get_personalization_prompt_block" in src
    assert "class ReasoningMode:" in src
    assert "ReasoningMode.STANDARD" in src
    print("PASS: test_respond_integration_source_wiring")


if __name__ == "__main__":
    tests = [
        test_feedback_effectiveness_and_sanitization,
        test_feedback_types_and_ignored_signal,
        test_repeated_threshold_confidence_and_adaptive_bound,
        test_explicit_preference_prompt_block_and_controls,
        test_conflict_penalty_protects_explicit_owner_preferences,
        test_contextual_decay_and_explicit_protection,
        test_owner_isolation_and_restart_persistence,
        test_correction_supersedes_and_transparency,
        test_recommendation_failure_lessons_unverified,
        test_correction_linked_failure_lesson,
        test_respond_integration_source_wiring,
    ]
    for fn in tests:
        fn()
    print("\nALL V18.2.2 PERSONALIZATION TESTS PASSED")

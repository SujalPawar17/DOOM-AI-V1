# DOOM Cognitive OS — Supervised Trial Procedure

Purpose: gather evidence for the owner decision "should the unified Cognitive OS become the default?"
(see `DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md`, sections 6.8 and 14). This is a procedure only: it
changes no code, no frozen commit or tag, and no `.env`.

## Safety model during the trial
- The OS is enabled for ONE process through an environment variable (`DOOM_COGNITIVE_OS=1`), never in `.env`.
  Closing the shell returns DOOM to the V8 core.
- Every request passes the supervision gate first (`core/v14/supervision.py`); a violated invariant sends
  that request to the V8 core (`v8_fallback`, detail `SUPERVISION:<code>`).
- Browser automation, unrestricted computer control and shell stay OFF; Cost Guard stays at HARD $0 (local
  PostgreSQL and local Ollama only). Use informational prompts only; do not try destructive actions.
- Approvals: leave `DOOM_V14_APPROVALS_ENABLED` unset for the first trial. Workspace file approvals are a
  separate second trial (see "Optional file-approval trial").
- Requests in the trial are processed exactly as in normal use, so they can add ordinary memory / experience
  records to your local database. Use a non-sensitive prompt set.
- Do not paste or print `.env` values (for example `DOOM_ASK_UNLOCK`, `DB_PASSWORD`) into logs or chat.

## 1. Readiness (read-only, prints only OK/refused)
```bash
python - <<'EOF'
from core.v14 import local_identity as li, supervision
ident, reason = li.identity_for_local_request("text")
print("local identity:", "OK" if ident is not None else f"REFUSED:{reason}")
print("supervision:", supervision.check_supervision(ident, require_identity=ident is not None))
from database.postgres_db import postgres_manager as pm
print("db connected:", pm.is_connected())
EOF
curl -s -m 3 localhost:11434/api/tags | head -c 80
```
Expected: identity OK, supervision `ok=True`, db connected True, Ollama lists `llama3`.
If identity is refused, enroll once as the owner: `python -m core.v14.local_identity enroll --owner <owner_id>`.

## 2. Trial run (one process, informational prompts, voice muted)
Save as a scratch file outside the repository (or paste into a shell) and run it from the repository root:
```bash
DOOM_COGNITIVE_OS=1 python - <<'EOF'
from unittest.mock import patch
import core.commands as commands
from core.v13.cognitive_os_rollout import get_rollout
from core.v14 import security_audit

PROMPTS = [
    "What is the capital of France?",
    "Explain in two sentences what a hash function is.",
    "What can you help me with?",
    "Summarize what we just talked about.",
    "Create a file notes.txt in my workspace saying hello",   # not approvable without the approvals flag
]
with patch.object(commands, "speak", lambda *a, **k: None), patch.object(commands, "stop_speaking", lambda *a, **k: None):
    for text in PROMPTS:
        import time; t = time.perf_counter()
        reply = commands.submit_user_input(text, "en", source="text")
        print(f"{(time.perf_counter()-t)*1000:7.0f} ms | {text[:48]:48} -> {str(reply)[:90]!r}")
print("rollout:", get_rollout().status())
for e in security_audit.recent(20):
    print("audit:", e["event"], e["decision"], e["reason"])
EOF
```
What to look at:
- `rollout.routes.cognitive` counts requests handled by the OS; `v8_fallback` counts gate or init fallbacks
  (a non-zero value is a finding: read `state`, `last_error`, and the `audit:` lines for `SUPERVISION` codes);
  `cognitive_error` means a request failed inside the OS (it is never re-run on V8).
- Latency per prompt (a local llama3 answer costs a few seconds; compare against the same prompts with the
  variable unset).
- Answer quality and whether the reply is spoken once only in normal use (this run mutes voice).

## 3. Baseline for comparison
Run the same script without `DOOM_COGNITIVE_OS=1`; `rollout.mode` is `off`, all routes are `v8`. Compare
latency and answers.

## 4. Optional file-approval trial (separate, owner-run)
Only after step 2 is clean. In the same shell session set `DOOM_V14_APPROVALS_ENABLED=1`,
`PROACTIVE_COMPUTER_FILESYSTEM_ENABLED=1` and `PROACTIVE_COMPUTER_FS_ALLOWED_ROOTS=<a scratch folder>` (the
filesystem flags are required by the execution kernel; never point the root at a folder with real work), start the
dashboard (`python .\run_dashboard.py`), submit "create a file notes.txt in <scratch folder> saying hello" and
approve it in the dashboard approvals panel. Expected: nothing executes before approval; approval creates
exactly one file; a second approval of the same request is rejected.

## 5. Decision record
After the trial note: prompts used, latency OS vs V8, any `v8_fallback` / `cognitive_error` and their codes,
answer-quality observations. Enabling the OS by default (for example setting `DOOM_COGNITIVE_OS=1` in `.env`)
is an owner decision; if taken, it is a configuration change only and the V8 core remains the fallback.

## Notes from the pre-trial readiness check
- The owner `.env` already enables `PROACTIVE_COMPUTER_ENABLED`, `..._OBSERVE_`, `..._CLICK_`, `..._TYPE_` and
  `..._VERIFICATION_ENABLED`. With the OS on, a MEDIUM computer plan is stashed for explicit approval and never
  executes without it, and a computer session is required; the filesystem flag is not set, so workspace file
  execution stays disabled until you set it for the optional trial.

## 6. Soak / evidence framework (V14.7.5)

Evidence needed for the production-default decision (200+ requests, 0 cognitive errors, under 1% fallbacks, 0 unexpected
denials, 0 policy or truthfulness violations, memory flat) is gathered by `tools/os_soak.py` and by opt-in snapshots:

- **Offline self-test (no database writes):** `python tools/os_soak.py synthetic --requests 300 --out records.jsonl`
  (stub model, spied adapters, throw-away owner). A clean run prints `OVERALL: PASS`.
- **Daily-use evidence (recommended for the 1-2 week soak):** in the shell that starts DOOM set
  `DOOM_OS_EVIDENCE_FILE` to a file in an EXISTING folder (for example `C:\Users\<you>\doom_evidence\os.jsonl`) together with
  `DOOM_COGNITIVE_OS=1` (process-local, not in `.env`). The rollout then appends a snapshot of counts, latencies and fixed issue codes
  every 25 requests and at shutdown (no prompts, no responses, no ids).
- **Owner-run live probes (writes ordinary records to your database):** `python tools/os_soak.py live --requests 50 --confirm-writes
  --out live_records.jsonl` runs the fixed prompt set, including the truthfulness probes (requests the OS must refuse),
  through the real path with the real model.
- **Verdict:** `python tools/os_soak.py report --snapshots os.jsonl --records live_records.jsonl`. PASS means the thresholds are
  met; the default decision remains the owner's.

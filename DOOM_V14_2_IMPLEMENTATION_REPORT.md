# DOOM V14.2 — Trusted Local Identity for Voice / Console: Implementation Report

**Branch:** `DOOM-V14-2`, from the V14.1 freeze `7d15931506a459f2c410ced0fbd79efab12d73a2` (untouched)
**Commits / tags / pushes:** none
**Design:** `DOOM_V14_2_IDENTITY_DESIGN.md`

## 1. Problem (traced from code)

Every voice and console input reaches V8 without an `ExecutionIdentity`, so it fails closed with `IDENTITY_REQUIRED`. The path is `submit_user_input` → `DOOMCore.process_request(identity=None)` → `prepare_v8_request` → `validate_execution_identity(None)`. It covers:
- `doom.py` (4 call sites);
- the dashboard clap/microphone listener `on_dashboard_clap`;
- `handle_command` / `handle_command_with_language`.

The opt-in Cognitive OS path instead used DoomOS's environment defaults (`"sujal"` / `"local"`). Dashboard ASK and `/api/command` already had trusted identity (V14.1).

## 2. What V14.2 adds

### 2.1 Canonical resolver — `core/v14/local_identity.py` (new)

- **Trust source:** an owner enrollment protected by **Windows DPAPI** (user scope), reusing the existing V6 vault primitives (`proactive.vault._dpapi_protect` / `_dpapi_unprotect`); no new cryptography.
  - Stored outside the repository at `%LOCALAPPDATA%\DOOM\local_identity.dpapi`.
  - Created only by an explicit owner command: `python -m core.v14.local_identity enroll --owner <id>`; `status` and `revoke` print status words only.
- **Owner:** the enrollment's owner must equal the configured DOOM owner (`proactive.config.OWNER_ID`, the same owner the ASK unlock issues), so there is one owner model.
- **Account binding:**
  - **Primary trust:** Windows user-scoped DPAPI; only the enrolling account can decrypt the blob.
  - **Defense in depth only:** the enrollment's `os_user` must equal `getpass.getuser()`. That value derives from the environment and process state, so it is **not** a security boundary.
- **Session:** per process and channel (`voice` | `console`): a random 64-hex `session_id` with a 12 h TTL (the ASK TTL).
- **Grant:** an opaque token signed with `HMAC-SHA256` and a process-ephemeral 32-byte key. The key is never persisted, logged or printed, so grants die with the process.
- **Request binding:** each request consumes a random **single-use ticket** bound to its session. Replays, foreign tickets and cross-channel use are refused.
- **Running-process revocation (R1 fix):** every ticket issue **and** redemption re-checks the enrollment the session was opened under.
  - The check compares a SHA-256 fingerprint of the file's exact encrypted bytes (`enrollment_fingerprint`). Any change, or a missing file, forces a full DPAPI reload.
  - A missing, corrupt, undecryptable, replaced or re-enrolled enrollment (different `enrollment_id` or owner, code `ENROLLMENT_CHANGED`) fails closed and permanently revokes the session.
  - A running process therefore stops authenticating without a restart, and old grants never resume.
  - The grant HMAC also covers the `enrollment_id`. The production loader requires a non-empty `enrollment_id`.
- **Fail closed:** invalid identity produces a fixed reason code only (`LOCAL_IDENTITY_NOT_ENROLLED`, `LOCAL_IDENTITY_UNREADABLE`, `OS_USER_MISMATCH`, `OWNER_MISMATCH`, `GRANT_INVALID`, `GRANT_EXPIRED`, `GRANT_REVOKED`, `TICKET_REPLAYED_OR_UNKNOWN`, `TICKET_SESSION_MISMATCH`, `CHANNEL_MISMATCH`, `CHANNEL_NOT_LOCAL`, `ENROLLMENT_CHANGED`).
- **Bounded state** (16 sessions, 256 unused tickets).
- **Shutdown:** `reset_local_identity()`, registered with `atexit`, revokes sessions and drops the key.
- **No network, HTTP, socket or IPC surface.** The identity has `computer_session_id=""`, so it never grants computer control.

### 2.2 Integration (single point)

- **`core/commands.py`:** `submit_user_input` resolves the identity from `source` (`voice` → voice channel, `text` → console channel); the caller cannot supply an owner or session.
  - **No identity:** speaks one refusal, `[V14.2] IDENTITY_REQUIRED: <code>`, and returns without touching any pipeline.
  - **Identity:** the request goes to `DOOMCore.process_request(..., identity=identity)` (V8 path), or to the V13.1 rollout with the identity.
- **`core/v13/cognitive_os_rollout.py`:** `route(..., identity=None)` is additive; with an identity, DoomOS is called with that `owner_id` / `session_id` instead of its environment defaults. Behavior without identity is unchanged.

`doom.py` (pre-existing user modification), STT, V9 voice, the dashboard and the IDE are **not modified**. Voice and the dashboard clap listener reach the resolver only through `submit_user_input`.

### 2.3 Tests

- **`test_v14_2_identity.py` (new):** 38 deterministic tests across the brief's categories A–O, plus voice/console integration and **7 R1 running-process revocation tests** (`TestRunningProcessRevocation`: revoke during a running process, re-enrollment, replaced or changed, corrupt or undecryptable, existing ticket, session or new ticket after revoke, restart after revoke, loader re-validation, and the production default path against an isolated temporary DPAPI file). It uses an in-memory enrollment loader or a real DPAPI blob in a temp directory; no real credentials, no network, no audio. The V8 pipeline is exercised with the V11.8 adapter spy.
- **Harness updates (assertions unchanged except one intended contract change):**
  - `test_v13_1_production_os.py` (`RolloutBase`, also used by V13.5) and `test_doom_unified_os.py` install a test resolver with an in-memory enrollment and the suite's own owner and session, because `submit_user_input` now requires a trusted identity.
  - **Intended change:** `test_doom_unified_os` now expects DoomOS to be called with `owner_id` / `session_id` from the local identity.
  - `test_v14_1_security.py::test_38` pins a not-enrolled resolver, so "identity-less voice fails safe" no longer depends on whether this machine has a real enrollment (found during regression; see the acceptance report §12).

## 3. Files (V14.2 change set: 11)

| Kind | Files |
|---|---|
| New source | `core/v14/local_identity.py` |
| Modified source | `core/commands.py`, `core/v13/cognitive_os_rollout.py` |
| New tests | `test_v14_2_identity.py` |
| Modified tests | `test_v13_1_production_os.py`, `test_doom_unified_os.py`, `test_v14_1_security.py` |
| Docs / evidence | `DOOM_V14_2_IDENTITY_DESIGN.md`, `DOOM_V14_2_IMPLEMENTATION_REPORT.md`, `DOOM_V14_2_FINAL_ACCEPTANCE_REPORT.md`, `DOOM_V14_2_PERFORMANCE_METRICS.json` |

**Not modified:** `doom.py`, `core/stt`, `core/voice`, `core/cinematic_voice.py`, `dashboard/*`, `ide/*`, V14.1 security modules, `orchestration/*`, `core/v10`–`v12`. The 23 pre-existing modified files and 152 pre-existing untracked files are untouched.

**Outside the repository:** `%LOCALAPPDATA%\DOOM\local_identity.dpapi`, the owner enrollment created during live validation (DPAPI-encrypted, not in git).

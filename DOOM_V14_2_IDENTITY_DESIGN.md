# DOOM V14.2 — Trusted Local Identity: Design

**Base:** V14.1 freeze `7d15931` (branch `DOOM-V14-2`). Design only; implementation follows this document.

## 1. Problem

Voice and console input reach the V8 pipeline without an `ExecutionIdentity`, so V8 fails closed with `[V8] IDENTITY_REQUIRED: IDENTITY_INTEGRATION`. The voice product is safe but unusable.

## 2. Current identity flow (traced from code)

| Path | Chain | Identity today |
|---|---|---|
| Voice (`doom.py`, 4 call sites; also the dashboard clap listener, `dashboard/server.py:227`) | `submit_user_input(text, lang, source="voice")` → `_v8_process` → `DOOMCore.process_request(text, lang, context)` → V8 `handle_v8_enabled_request(identity=None)` → `prepare_v8_request` → `validate_execution_identity(None)` | **none** → `IDENTITY_REQUIRED` |
| Console / typed text (`handle_command`, `handle_command_with_language` → `submit_user_input(source="text")`; committed `doom.py` uses `handle_command`) | same as voice | **none** → `IDENTITY_REQUIRED` |
| Cognitive OS (opt-in `DOOM_COGNITIVE_OS=1`) | `submit_user_input` → V13.1 rollout → `DoomOS.handle_text(text, lang, source)` | **synthesized** from env defaults (`DOOM_OWNER_ID` default `"sujal"`, `DOOM_SESSION_ID` default `"local"`) |
| Dashboard ASK (`/api/proactive/v8/command`) and `/api/command` | V14.1 boundary → ASK session row → `identity_from_ask_session_row` | **trusted** (unlock secret → server-side session) |

There is no dedicated DOOM console REPL in tracked code; the "console" channel is the typed-text API above.

## 3. Threat model

| Actor | Capability | Required outcome |
|---|---|---|
| Remote network caller | HTTP to 8000/8500 (loopback-only since V14.1) | Cannot obtain or use a local identity: there is no identity endpoint; HTTP routes never call the local resolver |
| Web page in the owner's browser | cross-site requests | Same as above (V14.1 CORS / Origin / CSRF unchanged) |
| Another Windows account on this PC | can read world-readable files | Cannot produce a valid enrollment: DPAPI blobs decrypt only for the enrolling account |
| A caller passing `owner_id` / `session_id` in requests, headers, query or context | arbitrary strings | Ignored: the identity comes only from the resolver |
| A stale or replayed in-process credential | old grant or ticket | Rejected: HMAC with a process-ephemeral key, expiry, single-use tickets |
| A process running as the owner's own OS account | full user privileges | **Out of scope.** It already has the owner's full authority (it can read `.env`, the DB and so on); no in-app mechanism can distinguish it. Documented limitation. |
| A person speaking near the microphone | voice input | **Out of scope:** no speaker verification (V9/STT frozen). The local identity asserts "this is the owner's enrolled device and session", not "this voice is the owner". Approval, Cost Guard and computer-session binding still gate every action. |

## 4. Trusted identity source

A **local owner enrollment**, protected with **Windows DPAPI** (user scope), stored outside the repository at `%LOCALAPPDATA%\DOOM\local_identity.dpapi`.

- **Created explicitly by the owner:** `python -m core.v14.local_identity enroll --owner <id>`.
- **Payload** (JSON, never printed): `owner_id`, `os_user`, `enrollment_id` (random), `enrolled_at`, schema version.
- **DPAPI implementation:** reused from the existing V6 vault (`proactive/vault._dpapi_protect` / `_dpapi_unprotect`). No new cryptography.

## 5. Why that source is trusted

- **Primary trust: Windows user-scoped DPAPI.** Only the enrolling Windows account can decrypt the blob; this OS-enforced, cryptographic property is the account binding.
- **Defense in depth only: the `os_user` consistency check.** The payload's `os_user` is compared with `getpass.getuser()`, which derives from the environment and process state and can be influenced. It is **not** a security boundary, and it provides no cryptographic or OS-enforced identity by itself.
- The enrollment's owner must equal the configured DOOM owner (`proactive.config.OWNER_ID`, the same owner the ASK unlock issues). There is one owner model, not a parallel one.
- The enrollment must be an explicit owner act; nothing in code creates it implicitly.

## 6. Owner identity derivation

`owner_id = enrollment.owner_id`, accepted only if it equals `proactive.config.OWNER_ID`. V14.2 adds no hardcoded owner. The pre-existing `DOOM_OWNER_ID` default in `proactive/config.py` is unchanged (out of scope) and is reported as a limitation.

## 7. Session identity derivation

On first use per process and channel, the resolver opens a **local session**:
- `session_id` = SHA-256 hex of 32 random bytes (64 characters, satisfies `IDENTITY_MAX_LEN = 64`);
- unique per process start and channel, never hardcoded;
- expires after 12 hours (the same TTL as the ASK session).

## 8. Request binding

Each request:
1. obtains a **single-use ticket** (random) for its session grant;
2. resolves `(grant, ticket, channel)` into `ExecutionIdentity(owner_id, session_id, computer_session_id="")`.

The grant is an opaque token, `HMAC-SHA256(process_key, owner|session|channel|expires|enrollment_id)`.

**Revocation check (R1 fix).** Every ticket issue and every ticket redemption re-checks the enrollment the session was opened under:
- **Fast path:** a SHA-256 fingerprint of the enrollment file's exact (encrypted) bytes. Identical bytes mean the same, already-validated enrollment.
- **Any byte change, or a missing file:** forces a full DPAPI reload and validation. Missing, corrupt, undecryptable, replaced or re-enrolled (different `enrollment_id` or owner) fails closed and **permanently revokes** that session.

A running process therefore stops authenticating as soon as the enrollment is revoked or changed, without a restart. Old grants never resume, even if the old file is restored. After re-enrollment, the next request opens a new session under the new enrollment. A loader without a fingerprint (test providers) is fully re-validated on every check. The `process_key` is 32 random bytes generated per process, held only in memory, and never persisted, logged or printed.

## 9. Voice binding

`core.commands.submit_user_input(source="voice")` → channel `voice`. This covers every `doom.py` voice call site and the dashboard clap listener. STT and V9 voice are untouched; the resolver consumes only the existing STT text.

## 10. Console binding

`submit_user_input(source="text")` → channel `console`. The same resolver and code path apply; there is no second mechanism.

## 11. Failure behavior

No valid identity (no enrollment, DPAPI failure, OS-user or owner mismatch, enrollment revoked or changed during a running process, forged, expired or revoked grant, replayed ticket, unknown channel) means **fail closed**:
- no pipeline call, no tool, no fallback identity;
- one spoken refusal: `[V14.2] IDENTITY_REQUIRED: <reason>`.

The reason is a fixed code that contains no identity material.

## 12. Replay protection

- Tickets are single-use and bound to one session.
- The consumed-ticket set is bounded (oldest entries evicted; evicted tickets are invalid anyway because they belong to no live issuance).
- Grants from a previous process fail the HMAC check (new process key).

## 13. Cross-user isolation

- **Owners:** sessions record their owner, and a grant for owner A can never yield owner B, because the HMAC covers the owner.
- **Sessions:** a ticket issued for session A is rejected for session B.
- **OS accounts:** a different Windows account cannot decrypt the enrollment.

## 14. Remote access prevention

- The resolver is in-process only: no HTTP route, socket or IPC endpoint.
- A static test asserts that no dashboard or IDE route handler imports or calls it. The only server-side caller is the dashboard's local microphone listener, via `submit_user_input`.
- Only the `voice` and `console` channels exist; anything else is refused.

## 15. Secret handling

The process key, grants, tickets and the enrollment payload are never logged, printed or placed in errors. Refusal reasons are fixed codes. The enrollment file lives outside the repository and is DPAPI-encrypted.

## 16. Interaction with V14.1 authentication

Unchanged. Dashboard and IDE requests still use the ASK session via the V14.1 boundary; the local resolver is never used for HTTP requests.

## 17. Interaction with authorization

The resolved identity enters the existing V8 pipeline, which plans, applies Cost Guard and authorizes exactly as for an ASK identity.
- The local identity has `computer_session_id=""`, so computer steps return `SESSION_UNAVAILABLE` / approval-required.
- No capability is granted by identity alone.

## 18. Interaction with approval

`APPROVAL_REQUIRED` plans are stashed under the local `(owner, session)` (V8 store). V8 claims require the **same** owner and session, so an ASK dashboard session cannot claim a voice-session approval and vice versa. This fails closed; the cross-channel approval UX is V14.3. Legacy approvals bind to the requesting identity (V14.1 context variable).

## 19. Interaction with Cost Guard

Unchanged: Cost Guard runs before the executor regardless of identity.

## 20. Interaction with verification

Unchanged: verification adapters run after execution; identity does not alter results.

## 21. Test strategy

`test_v14_2_identity.py`, deterministic, with an in-memory enrollment loader and fake DPAPI. It has no real credentials and makes no network calls. Categories A–O per the V14.2 brief: trust, missing, spoofing, owner and session isolation, replay, expiry, remote, authorization, approval, Cost Guard, verification, restart, secret safety, regression.

## 22. Explicit non-goals

Speaker verification; STT or V9 changes; a remote or network identity; approval consolidation or per-command terminal approval (V14.3); Cognitive OS default (V14.4); lazy DB (V14.5); new computer capabilities; changing the pre-existing `DOOM_OWNER_ID` default.

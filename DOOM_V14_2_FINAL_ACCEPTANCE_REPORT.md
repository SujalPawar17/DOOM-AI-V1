# DOOM V14.2 — Trusted Local Identity: Final Acceptance Report

**Decision: PASS.**
- All critical identity and security contracts pass (§5), including **running-process revocation** (R1, fixed and verified after the V14.2 review).
- V14.2 establishes trusted local **Windows-account / device / session** identity, **not speaker identity**. The local identity authenticates the **owner's enrolled Windows account and process session**, not the **speaker**.
- The documented non-critical limitations (§15) are accepted scope boundaries, not conditions. Speaker verification is out of scope (STT and V9 are frozen). Approval, Cost Guard and computer-session binding still gate every action.

## 1. Scope

Give voice and console input a trusted local identity so that legitimate local requests enter the existing pipeline instead of failing with `IDENTITY_REQUIRED`, without weakening V14.1.

**Not in scope:** approval consolidation and per-command terminal approval (V14.3), Cognitive OS default (V14.4), lazy DB (V14.5), STT/V9 changes, computer capabilities.

## 2. Architecture

```
voice (STT text) / console text
  → core.commands.submit_user_input(source)          (single integration point)
  → core.v14.local_identity.identity_for_local_request(source)
      enrollment (DPAPI, owner == configured owner, same OS user)
      → local session (random id, 12 h) → HMAC grant (process key) → single-use ticket
      → ExecutionIdentity(owner, session, computer_session_id="")
  → existing pipeline: DOOMCore.process_request(identity=…) [V8]  |  V13.1 rollout → DoomOS(owner, session)
  → Cost Guard → authorization / approval → execution → verification → response → V9 speak (unchanged)
no identity → "[V14.2] IDENTITY_REQUIRED: <code>" (one spoken refusal, no pipeline)
```

## 3. Identity trust model

| Element | Source | Trusted because |
|---|---|---|
| Owner | DPAPI enrollment, must equal `proactive.config.OWNER_ID` (the same owner the ASK unlock issues) | only the enrolling Windows account can decrypt it; one owner model |
| Device / OS account | **Primary:** Windows user-scoped DPAPI. **Defense in depth only:** the enrollment `os_user` must equal `getpass.getuser()` (environment-derived; not a security boundary) | the DPAPI user scope is OS-enforced and cryptographic; the `os_user` check is not |
| Enrollment liveness | the enrollment fingerprint and `enrollment_id` are re-checked on every ticket issue and redemption | revoked, replaced, changed or unreadable enrollment stops a running process immediately |
| Session | random 64-hex per process and channel | unguessable; dies with the process (ephemeral HMAC key) |
| Request | single-use ticket bound to the session | replay-resistant |

## 4. Threat model (summary; design §3)

| Actor | Outcome |
|---|---|
| Remote network caller | No identity endpoint; HTTP routes never reach the resolver |
| Web page | Unchanged V14.1 boundary |
| Another Windows account | Cannot decrypt the enrollment |
| Request / header / query / body identity fields | Ignored; there is no parameter to supply them |
| Stale or replayed credentials | Rejected (HMAC, expiry, revocation, single-use tickets) |
| A process running as the owner's own OS account | **Out of scope**: it already holds the owner's full authority |
| A person speaking near the microphone | **Out of scope**: no speaker verification (§15) |

## 5. Security contracts

| Contract | Status | Evidence (`test_v14_2_identity.py` unless noted) |
|---|---|---|
| Local-only identity | PASS | `H1` (`http` / `remote` / `dashboard` / empty channels refused), `H2` (no dashboard or IDE route reaches `submit_user_input` or the resolver; the module has no socket, HTTP, uvicorn or `0.0.0.0`) |
| No caller-supplied owner trust | PASS | `C1` (enrollment for another owner refused; `enroll` refuses non-configured owners), `C3` (no `owner_id` parameter exists; identity-like text ignored) |
| No caller-supplied session trust | PASS | `C3`, `C2` (forged, empty or garbage grants refused) |
| Owner isolation | PASS | `D1` (tampered owner breaks the HMAC → `GRANT_INVALID`), `B3` (another OS user refused) |
| Session isolation | PASS | `E1` (ticket bound to its session), `E2` (channel-bound), `E3` (4 distinct sessions across 2 processes × 2 channels) |
| Replay protection | PASS | `F1` (ticket single-use; unknown ticket refused), `F2` (grant from a previous process refused) |
| Expiration | PASS | `G1` (`GRANT_EXPIRED` after TTL) |
| Restart behavior | PASS | `M1` (shutdown revokes; restart gives a new session), `M2` (one session per channel, tickets consumed), `M3` (bounded state); live: new session after process restart |
| Fail-closed behavior | PASS | `B1` / `B2` / `B3`, `V3` (no enrollment → `[V14.2] IDENTITY_REQUIRED: LOCAL_IDENTITY_NOT_ENROLLED`, pipeline never reached, one spoken reply); live: revoked enrollment refused for a new process |
| **Running-process revocation (R1)** | PASS | Enrollment revocation is checked on every ticket issue and redemption, so a running process detects a missing, changed, replaced, revoked or undecryptable enrollment and fails closed without a restart. Evidence: `TestRunningProcessRevocation` R1–R7 (scenarios 1–18): revoke during a running process → refused (`R1`); re-enroll → old grant stays revoked, new enrollment accepted with a new session (`R2`, `R7`); replaced or changed (`R3`); corrupt or undecryptable, and old session not revived when the file returns (`R4`, `R7`); existing ticket, session and new ticket after revoke, and restart after revoke (`R5`); loader re-validation (`R6`); production default path on an isolated DPAPI file (`R7`). Review harness R1: previously **FAIL**, now **PASS**. |
| Authorization preservation | PASS | `I1` (V8 accepts the identity; `computer_session_id` always empty, so no computer authority) |
| Approval preservation | PASS (stricter) | `J1`: approval-required plans return `APPROVAL_REQUIRED`, 0 adapter calls, `RISK_NOT_APPROVABLE`, no claimable approval; `J2`: V8 claims are owner- and session-bound |
| Cost Guard preservation | PASS | `K1` (unattested `world_act` → `skip_execution`, 0 adapter calls) |
| Verification preservation | PASS | `L1` (verification failure → not success) |
| Secret non-disclosure | PASS | `N1` (grant, ticket, session id and process key absent from the audit trail, errors and `repr`), `N2` (CLI prints status words only); live: no identity material in stdout; enrollment encrypted at rest (`A2`) |
| Voice / console / Cognitive OS binding | PASS | `V1`, `V2` (same resolver, distinct sessions), `V4` (DoomOS receives the local owner and session, not `"local"`) |
| V14.1 security unchanged | PASS | `test_v14_1_security.py` 44/44 (dashboard and IDE untouched) |

## 6. Implementation

See `DOOM_V14_2_IMPLEMENTATION_REPORT.md`. Source changes:
- `core/v14/local_identity.py` (new);
- `core/commands.py` (single integration point);
- `core/v13/cognitive_os_rollout.py` (additive `identity` parameter).

## 7. Voice integration

All 4 `doom.py` voice call sites and the dashboard clap listener go through `submit_user_input(source="voice")`. STT, V9 voice and `doom.py` are unmodified.

## 8. Console integration

`handle_command` / `handle_command_with_language` → `submit_user_input(source="text")` → `console` channel. Same resolver; no second mechanism.

## 9. Dashboard compatibility

The dashboard is not modified and still uses the ASK session identity (V14.1). Local and ASK identities share one representation (`ExecutionIdentity`) and one owner.

## 10. Test results (serial)

| Suite | Result |
|---|---|
| `test_v14_2_identity.py` | **38/38** (31 original + 7 R1 running-process revocation; stable; also with a real enrollment present) |
| Review negative-test harness (28 cases: tickets, spoofing, isolation, revocation, DPAPI) | **28/28** (R1 previously FAIL, now PASS) |
| Mutation tests (fail-open resolver, dropped identity, test-injection leakage, **revocation check bypassed**) | **14/14 detected**; disabling the revocation check makes R1, R2, R5 and R7 fail |
| `test_v14_1_security.py` | **44/44** |
| V13.1 production OS / V13.5 integration / unified OS | 9/9, 4/4, 12/12 |

## 11. Live validation (headless, real DPAPI enrollment, real V8 pipeline and local model, no audio)

| Check | Result |
|---|---|
| Enrollment (`enroll` / `status`) | `ENROLLED`; 358-byte DPAPI file outside the repository; not visible to git |
| "Hello DOOM, what is your status?" via voice and via console | real reply; **no `IDENTITY_REQUIRED`**; identity reached the pipeline; owner = configured owner; distinct voice/console sessions; no computer session |
| Tools executed | 0 |
| Identity material in output | none |
| Restart (second process) | new session (one-way fingerprints `af5ce2fd` → `d3e6e1b3`) |
| Revoke → request (new process) → re-enroll | `REVOKED` → `[V14.2] IDENTITY_REQUIRED: LOCAL_IDENTITY_NOT_ENROLLED` (pipeline not reached) → `ENROLLED`. Running-process revocation is proven by the automated R1 tests on an isolated enrollment; the real enrollment was not revoked for it. |
| Resolver state / threads | 2 sessions, 0 pending tickets; thread delta 0 |

## 12. Regression results

| Suite set | Result | vs V14.1 |
|---|---|---|
| V8–V13 serial (98 suites, global interpreter) | **1965 / 16 / 8 / 0** | identical: the same 16 historical V8 failures, 0 new, 0 changed suite counts |
| V9 voice | 101/101 | identical |
| 15 pre-V8 dashboard / legacy suites (venv) | 472 / 12 / 1 | identical |

**Found and fixed during regression:** after live validation created a real enrollment, V14.1's `test_38` ("identity-less voice fails safe") began resolving a real identity, because it relied on machine state. The test now pins a not-enrolled resolver; its assertions are unchanged. All suites that call `submit_user_input` now inject their own resolver, making them hermetic.

## 13. Static security audit (V14.2 change set)

| Check | Finding |
|---|---|
| eval / exec / `shell=True` / subprocess / `os.system` | none |
| Network, bind, uvicorn, FastAPI, browser automation | none |
| File writes | owner-run enrollment / revoke CLI only (enrollment path; atomic temp-file-and-replace); not network-reachable (INFO) |
| Identity from request input | none; DoomOS `owner_id` / `session_id` come only from the resolved identity |
| Hardcoded identity | none added (no `"sujal"`, `"local"`, `"admin"`, `"default_user"`, `"local_user"` in V14.2 code) |
| Token / cookie / identity logging | none; the CLI prints fixed status words only |
| HARD $0 | no new dependency or service |

## 14. Performance / reliability

| Metric | Result |
|---|---|
| Identity resolution per request | **≈0.7 ms** after the R1 fix (real enrollment, 1,000 requests: mean 0.82, p50 0.69, p95 1.42 ms). Before the fix it was ≈0.06 ms; the increase is the security check itself: two small file reads and SHA-256 hashes per request (ticket issue and redemption). Negligible against a voice request (seconds); intentionally not optimized away. |
| Enrollment decrypt | at session open, plus whenever the enrollment file's bytes change (or on every check for fingerprint-less test loaders) |
| Threads | no worker or monitor added; live thread delta 0 |
| State | bounded (16 sessions, 256 tickets); cleared at shutdown |
| 1,000-cycle audit (after the R1 fix; `DOOM_V14_2_PERFORMANCE_METRICS.json`) | **13/13 bounds**, 0 errors, 0 duplicates, 10/10 approvals, threads 2→3→2, RSS 155.4→173.9 MB, steady growth 652.7 KB |
| Throughput | 13.78 cycles/s. Earlier back-to-back runs under the same load: V14.1 freeze 12.60 / 12.32 vs V14.2 12.23 / 12.79, so **no regression** (machine load). The audited DoomOS path does not use the local resolver. |

## 15. Known limitations (non-critical)

1. **No speaker verification.** Local identity = the owner's enrolled Windows account and the DOOM process session; anyone speaking to the microphone of the owner's running, enrolled DOOM is treated as that local session. Out of scope (STT and V9 frozen). Mitigations: approval, Cost Guard and the computer-session requirement still gate actions.
2. **Same-account processes** can use the owner's identity. This is inherent; such processes already have the owner's full authority.
3. **Voice-raised approval-required plans cannot be approved** (V8 stashes only computer-session-bound plans; the local identity has none). This is stricter, not weaker. A cross-channel approval UX is V14.3.
4. **No computer control by voice** (no computer session). By design.
5. **Pre-existing:** `DOOM_OWNER_ID` defaults to `"sujal"` in `proactive/config.py` / `core/v12/doom_os.py` (not changed; V14.2 adds no hardcoded owner).
6. **The enrollment CLI is slow to start** (about 1–2 minutes here) because importing DOOM's config chain connects to the database at import time. That is the V14.5 lazy-DB item; it is not caused by identity.

## 16. Explicit V14.3 deferrals

Approval consolidation; cross-channel (voice → dashboard) approval UX; per-command agent/terminal approval; legacy approval session binding for identity-less requests (V14.1 contracts 25–26).

## 17. Git state

| Item | Value |
|---|---|
| Branch | `DOOM-V14-2` (from `7d15931`) |
| V14.1 freeze commit | `7d15931` untouched (`DOOM-V14` still points to it) |
| Commits / tags / pushes | none / none / none |
| Staged | nothing |
| V14.2 change set | 11 files: 5 modified tracked + 6 new (§3 of the implementation report) |
| Pre-existing work | 23 modified files byte-identical; 152 untracked files present |

## 18. Final decision

**PASS.** Trusted local Windows-account / device / session identity works for voice and console.
- **No critical failures:** no identity forgery; no owner or session isolation failure; no remote acquisition; no bypass of authorization, approval or Cost Guard; no secret leak; no stale identity after restart; **no authentication after enrollment revocation, including in a running process (R1)**; no anonymous or default fallback; V14.1 security intact.
- **Accepted, documented limitations (§15):** no speaker verification; same-account processes share the trust boundary; cross-channel approval deferred to V14.3; no voice computer control; the pre-existing `DOOM_OWNER_ID` default; enrollment CLI startup overhead (V14.5).

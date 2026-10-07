# DOOM Model Router — HARD $0 Cost Audit (V14.8)

Evidence checked: 2026-10-07 against the providers' own documentation. Policy code: `core/v14/provider_policy.py`.
Principle: "the provider offers a free tier" is **not** "this DOOM path cannot bill the owner". A hosted provider is
auto-routed only when DOOM can show that, or the owner has explicitly attested the facts DOOM cannot verify from an API key.

## Approved automatic priority (owner decision)

`NVIDIA → Groq → Ollama`, among providers eligible under HARD $0 only. Ineligible providers are skipped, never silently used.

## Per-provider audit

| Provider | Configured / enabled (names only) | Models | Local / remote | Free tier? | Possible paid tier? | Provably $0 for DOOM? | Eligibility | Decision |
|---|---|---|---|---|---|---|---|---|
| NVIDIA NIM | key present, `NIM_ENABLED=true` | `nvidia/nemotron-3-ultra-550b-a55b` | remote (`integrate.api.nvidia.com`) | Developer Program: free hosted NIM access for prototyping/research/development/testing; ~40 rpm | Production use requires NVIDIA AI Enterprise; no metered billing documented | No — program membership cannot be verified from a key | `UNKNOWN_COST` until `DOOM_ATTEST_NVIDIA_FREE_ACCESS=1`; then `FREE_ELIGIBLE` | Priority 1 once owner attests; official host, configured model, not deprecated |
| Groq | key present, `GROQ_ENABLED=true` | `openai/gpt-oss-120b` (Free: 30 RPM / 1K RPD / 8K TPM / 200K TPD) | remote (`api.groq.com`) | Free plan never charges (HTTP 429 at limits) | Developer tier needs an explicit upgrade with a payment method | No — plan of a key cannot be verified | `UNKNOWN_COST` until `DOOM_ATTEST_GROQ_FREE_PLAN=1`; then `FREE_ELIGIBLE` | Priority 2 once owner attests; deprecated models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`, `qwen/qwen3-32b`, …) never routed |
| Ollama | local, `llama3` | `llama3` | local loopback | n/a | none | Yes (no network/account) | `LOCAL_FREE` (loopback only) | Priority 3, always eligible |
| OpenAI | no key; `OPENAI_ENABLED=true` | — | remote | no | yes | No | `PAID` | Permanently excluded from routing and UI |
| Gemini | no key; `GEMINI_ENABLED=true` | — | remote | free tier exists, can convert to paid | yes | No | `PAID` (never auto-routed) | Removed from routing and dashboard |
| AWS Bedrock / Claude | AWS keys present; `BEDROCK_ENABLED=false` | — | remote | no | yes (metered) | No | `PAID` | Removed from routing and dashboard |

## Enforcement (defence in depth)

1. **Router**: `capability_priorities` contain only `nim/groq/ollama`; `_policy_allows()` gates every candidate; cost tier no longer re-sorts the owner order; provider override must be policy-allowed.
2. **Cost Guard**: default registry unchanged (`nim`/`groq` remain `UNKNOWN` → BLOCK). The owner attestation yields a dynamic FREE_TIER attestation pinned to the exact configured model, and only if the request host is the official host. Hijacked `NVIDIA_NIM_BASE_URL` / `GROQ_BASE_URL`, deprecated or missing models, or a missing key revoke it. OpenAI/Gemini/Bedrock always BLOCK.
3. **Dashboard**: `/api/agent/models` and `/api/system/intelligence` are policy-derived (real model, eligibility, status, reasons, priority); no paid cards, no keys.
4. **V8 conversation**: stays locked to local Ollama (personal context never leaves the machine). Remote routing applies to `ModelRouter`/agent chat only. Routing V8 conversation to remote providers would be an owner decision.

## Default result (today)

Neither attestation flag is set, so the effective route is **Ollama only** (fail closed). I do not edit `.env`.

## Owner action

After verifying the accounts yourself, set in `.env`:

- `DOOM_ATTEST_NVIDIA_FREE_ACCESS=1` — NVIDIA Developer Program free hosted access, personal prototyping use (production use would need AI Enterprise).
- `DOOM_ATTEST_GROQ_FREE_PLAN=1` — Groq account is on the Free plan: no payment method, never upgraded.

Remove the flag if either fact stops being true. The router then returns to NVIDIA → Groq → Ollama automatically.

## Sources

- https://docs.api.nvidia.com/nim/docs/api-quickstart
- https://docs.api.nvidia.com/nim/docs/product
- https://console.groq.com/docs/rate-limits
- https://console.groq.com/docs/billing-faqs
- https://console.groq.com/docs/deprecations

## Limitations

Provider terms change; the evidence date above is when it was checked. Free-plan limits and NVIDIA's "development/testing only" scope are the provider's terms, and compliance with them is the owner's attestation.

## Verification note (post-freeze)

Router states A (neither attested: Ollama only), B (NVIDIA only: NVIDIA -> Ollama), C (Groq only: Groq -> Ollama) and D (both: NVIDIA -> Groq -> Ollama) are covered by `test_v14_8_postfreeze.py`; timeouts, 429s, deprecated/blank models and disabled providers fall through to the next eligible provider and never to a paid one. The attestation flags are owner statements; DOOM cannot inspect billing, and nothing here claims Groq or NVIDIA are free for an arbitrary account. A live server run confirmed the default state (Ollama only, nim/groq `NOT_ELIGIBLE`). No real NVIDIA/Groq request was made.

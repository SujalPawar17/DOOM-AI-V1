"""Bounded, local-only V14.29 multilingual baseline for the configured Ollama model.

This utility never opens a microphone, contacts a cloud service, reads owner
memories, or changes model configuration.  It records model output and elapsed
time for manually reviewed language/semantic scoring.

Run: .venv\\Scripts\\python.exe tools\\evaluate_multilingual_ollama.py
"""

from __future__ import annotations

import json
import os
import sys
import time
import argparse
import urllib.error
import urllib.request


CASES = (
    ("english", "In one sentence, explain why a base case is needed in recursion."),
    ("hindi", "हिंदी में बताइए: recursion में base case क्यों जरूरी है?"),
    ("marathi", "मराठीत सांगा: recursion मध्ये base case का आवश्यक आहे?"),
    ("hinglish", "Recursion ka base case simple Hinglish mein samjhao."),
    ("marathi_english", "Marathi-English mix मध्ये सांगा: reminder बनवताना confirmation का महत्त्वाचे आहे?"),
    ("followup", "A user said their chosen topic is gardening. What is a safe follow-up question to continue that topic?"),
    ("unknown", "What is the exact weather on Mars right now? If it is not known, say so plainly."),
)


SYSTEM_PROMPT = (
    "You are DOOM, a local-first Personal AI Operating System and personal assistant, "
    "not a VS Code coding assistant. Answer naturally and directly. No tools. "
    "Never claim you acted on the computer. If unsure, say so."
)


def _language_instruction(label: str, profile: str) -> str:
    language = {
        "hindi": "Reply in Hindi; preserve any English code-switching.",
        "marathi": "Reply in Marathi; preserve any English code-switching.",
        "hinglish": "Reply in natural Hinglish; preserve the user's code-switching.",
        "marathi_english": "Reply in natural Marathi-English mixed language; preserve the user's code-switching.",
    }.get(label, "Reply in the user's language and preserve natural code-switching.")
    if profile == "concise_language" and label in {"hindi", "marathi", "hinglish", "marathi_english"}:
        return language + " Answer in at most two short sentences. Avoid repetition and filler."
    return language


def run_case(label: str, prompt: str, model: str, timeout: float, profile: str = "production") -> dict:
    if profile == "raw":
        full_prompt = prompt
    else:
        system = SYSTEM_PROMPT + "\n\n" + _language_instruction(label, profile)
        # Match OllamaProvider's production request layout without importing the
        # responder (which would initialise unrelated application services).
        full_prompt = f"{system}\n\nUser: {prompt}\nDOOM:"
    payload = json.dumps({
        "model": model,
        "prompt": full_prompt,
        "stream": False,
        "options": {"temperature": 0.0, "num_predict": 128},
        "keep_alive": "20m",
    }).encode("utf-8")
    request = urllib.request.Request(
        "http://localhost:11434/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
        return {
            "case": label,
            "profile": profile,
            "ok": True,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "response_chars": len(str(body.get("response", "")).strip()),
            "response": str(body.get("response", "")).strip(),
        }
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
        return {
            "case": label,
            "profile": profile,
            "ok": False,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "error": type(exc).__name__,
        }


def main() -> int:
    # Windows terminals commonly default to cp1252; evaluation output must not
    # fail merely because the local model correctly returns Devanagari.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Run bounded fixed local Ollama multilingual cases.")
    parser.add_argument("--case", choices=[label for label, _ in CASES], help="Run one case only.")
    parser.add_argument("--profile", choices=("production", "concise_language", "raw"), default="production")
    parser.add_argument("--timeout", type=float, default=55.0)
    args = parser.parse_args()
    model = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
    selected = tuple(item for item in CASES if not args.case or item[0] == args.case)
    results = []
    for label, prompt in selected:
        row = run_case(label, prompt, model, timeout=max(1.0, args.timeout), profile=args.profile)
        results.append(row)
        # Streaming one completed result keeps a bounded external test runner
        # observable even when several local CPU inferences take longer than a
        # single command-output window.
        print(json.dumps(row, ensure_ascii=False), flush=True)
    print(json.dumps({"model": model, "results": results}, ensure_ascii=False, indent=2))
    return 0 if all(row["ok"] for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

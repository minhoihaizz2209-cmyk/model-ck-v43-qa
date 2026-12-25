"""Tier-1 language model access with hard token accounting.

Providers:
- AgyClient: the Antigravity CLI in headless plan mode (read-only: it is told not to run commands or edit files).
- OfflineClient: no model at all. Callers fall back to deterministic extractive output that is labelled as such. Costs 0 tokens.
Token counts are ESTIMATES (characters / 3, conservative for Vietnamese); the CLI does not report usage.
"""
import json
import math
import os
import re
import subprocess
from pathlib import Path


class LLMUnavailable(Exception):
    """No model answer could be obtained (offline provider, CLI missing, timeout, unusable output)."""


class TokenBudgetExceeded(Exception):
    def __init__(self, message, scope):
        super().__init__(message)
        self.scope = scope                       # "run" (data overload -> escalate) or "day" (quota exhausted -> defer/escalate)


def estimate_tokens(text):
    return math.ceil(len(text) / 3)


def extract_json(text):
    """Pull the first JSON object or array out of a model reply (fenced or bare)."""
    m = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    candidates = [m.group(1)] if m else []
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start >= 0:
        candidates.append(text[start:max(text.rfind("}"), text.rfind("]")) + 1])
    for c in candidates:
        try:
            return json.loads(c)
        except ValueError:
            continue
    raise LLMUnavailable("model reply contained no valid JSON")


class OfflineClient:
    name = "offline"

    def complete(self, prompt, timeout=None):
        raise LLMUnavailable("offline provider: no language model is configured")


class MockClient:
    """Deterministic stand-in for tests and simulations (provider: mock). Replies with an empty JSON list, so callers exercise their validation
    and fallback paths while budgets and the token ledger behave exactly as with a real model. Never used unless explicitly configured."""
    name = "mock"

    def complete(self, prompt, timeout=None):
        return "[]"


class AgyClient:
    name = "agy"
    GUARD = "You are answering in read-only mode. Do not run shell commands, do not create or modify any file. Reply with the answer only.\n\n"

    def __init__(self, exe, workdir):
        self.exe, self.workdir = str(exe), Path(workdir)

    @staticmethod
    def locate(env=None):
        env = os.environ if env is None else env
        for cand in (env.get("AGY_PATH"), Path.home() / ".gemini" / "bin" / "agy.exe", Path.home() / ".gemini" / "bin" / "agy"):
            if cand and Path(cand).is_file():
                return str(cand)
        return None

    def complete(self, prompt, timeout=240):
        self.workdir.mkdir(parents=True, exist_ok=True)
        text = self.GUARD + prompt
        if len(text) > 6000:                     # long prompts go through a file: Windows command lines are length-limited
            f = self.workdir / f"prompt_{abs(hash(text)) % 10 ** 10}.md"
            f.write_text(text, encoding="utf-8")
            text = self.GUARD + f"Read the file {f} and follow the instructions in it exactly."
        try:
            p = subprocess.run([self.exe, "-p", text, "--mode", "plan", "--print-timeout", f"{int(timeout)}s"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=timeout + 30, stdin=subprocess.DEVNULL, cwd=str(self.workdir))
        except (OSError, subprocess.TimeoutExpired) as e:
            raise LLMUnavailable(f"agy call failed: {type(e).__name__}") from None
        if p.returncode != 0 or not p.stdout.strip():
            raise LLMUnavailable(f"agy exited with code {p.returncode}: {(p.stderr or p.stdout)[-300:]}")
        return p.stdout.strip()


class Tier1:
    """Budget-enforcing wrapper. Every call is checked against the per-run cap and the daily cap BEFORE it is made, then written to token_ledger."""

    def __init__(self, client, store, cfg, job=None, clock=None):
        self.client, self.store, self.job, self.clock = client, store, job, clock
        self.run_cap, self.day_cap, self.timeout = cfg["llm"]["max_tier1_tokens_per_run"], cfg["llm"]["tier1_daily_token_budget"], cfg["llm"]["timeout_sec"]
        self.used = 0

    @property
    def available(self):
        return self.client.name != "offline"

    def check(self, prompt_tokens, reserve=1500):
        need = prompt_tokens + reserve
        if self.used + need > self.run_cap:
            raise TokenBudgetExceeded(f"this run would use about {self.used + need} tokens, above MAX_TIER1_TOKENS_PER_RUN={self.run_cap}", "run")
        today = self.store.tokens_used(self.clock().date())
        if today + need > self.day_cap:
            raise TokenBudgetExceeded(f"daily Tier-1 budget exhausted: {today} used of {self.day_cap}", "day")

    def complete(self, prompt):
        self.check(estimate_tokens(prompt))
        reply = self.client.complete(prompt, timeout=self.timeout)
        p, c = estimate_tokens(prompt), estimate_tokens(reply)
        self.used += p + c
        self.store.add_tokens(self.clock(), self.client.name, "tier1_antigravity", p, c, self.day_cap, self.job)
        return reply

    def json(self, prompt):
        return extract_json(self.complete(prompt))


def make_client(cfg, env=None):
    provider = cfg["llm"]["provider"]
    if provider == "offline":
        return OfflineClient()
    if provider == "mock":
        return MockClient()
    exe = AgyClient.locate(env)
    if exe:
        return AgyClient(exe, Path(cfg["resolved"]["runs_dir"]).parent / "llm")
    return OfflineClient()

"""AI token usage: counting, pricing, history, and cost estimates.

Prices are dollars per 1M tokens. The defaults are published list prices at the
time of writing; OpenAI changes them, so they can be overridden in Settings
(stored in data/settings.json as ai_price_input / ai_price_cached / ai_price_output).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

# $ per 1M tokens: input, cached input, output. Longest matching prefix of the model name wins.
DEFAULT_PRICES: dict[str, dict[str, float]] = {
    "gpt-5.5": {"input": 5.00, "cached": 0.50, "output": 30.00},
}

HISTORY_KEEP = 500
_lock = threading.Lock()


def prices_for(model: str, settings: dict | None = None) -> dict | None:
    """Prices to use, or None if unknown (then only token counts are shown)."""
    s = settings or {}
    custom = {k: s.get(f"ai_price_{k}") for k in ("input", "cached", "output")}
    if custom["input"] is not None and custom["output"] is not None:
        return {"input": float(custom["input"]), "output": float(custom["output"]),
                "cached": float(custom["cached"] if custom["cached"] is not None else custom["input"]),
                "source": "settings"}
    m = (model or "").lower()
    match = max((k for k in DEFAULT_PRICES if m.startswith(k)), key=len, default=None)
    if match is None:
        return None
    return {**DEFAULT_PRICES[match], "source": "default"}


def cost(tokens: dict, prices: dict | None) -> float | None:
    if not prices:
        return None
    uncached = max(0, tokens.get("input", 0) - tokens.get("cached", 0))
    return (uncached * prices["input"] + tokens.get("cached", 0) * prices["cached"]
            + tokens.get("output", 0) * prices["output"]) / 1e6


class Usage:
    """Adds up the `usage` of every model response in one job."""

    def __init__(self):
        self.input = self.cached = self.output = self.calls = 0

    def add(self, resp) -> None:
        u = getattr(resp, "usage", None)
        if u is None:
            return
        self.calls += 1
        self.input += int(getattr(u, "prompt_tokens", 0) or 0)
        self.output += int(getattr(u, "completion_tokens", 0) or 0)   # includes reasoning tokens
        details = getattr(u, "prompt_tokens_details", None)
        self.cached += int(getattr(details, "cached_tokens", 0) or 0) if details is not None else 0

    def tokens(self) -> dict:
        return {"input": self.input, "cached": self.cached, "output": self.output, "calls": self.calls}


def describe(tokens: dict, dollars: float | None) -> str:
    total = tokens.get("input", 0) + tokens.get("output", 0)
    s = f"{_k(total)} tokens ({_k(tokens.get('input', 0))} in, {_k(tokens.get('output', 0))} out)"
    return s + (f" ≈ {money(dollars)}" if dollars is not None else "")


def _k(n: float) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(int(n))


def money(d: float) -> str:
    return f"${d:.3f}" if d < 0.1 else f"${d:.2f}"


# ---------------------------------------------------------------- history --

def history_path(root: Path) -> Path:
    return root / "ai_usage.json"


def load_history(root: Path) -> list[dict]:
    try:
        return json.loads(history_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def record(root: Path, kind: str, model: str, tokens: dict, dollars: float | None, ok: bool = True) -> None:
    if not tokens.get("calls"):
        return
    with _lock:
        h = load_history(root)
        h.append({"time": time.time(), "kind": kind, "model": model, "ok": ok, **tokens,
                  "cost": round(dollars, 6) if dollars is not None else None})
        p = history_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(h[-HISTORY_KEEP:]), encoding="utf-8")
        tmp.replace(p)


def totals(root: Path, prices: dict | None) -> dict:
    """Spend this month and over the kept history (cost recomputed when it wasn't known)."""
    h = load_history(root)
    now = time.localtime()
    month_start = time.mktime((now.tm_year, now.tm_mon, 1, 0, 0, 0, 0, 0, -1))

    def tot(rows):
        tok = sum(r.get("input", 0) + r.get("output", 0) for r in rows)
        costs = [r["cost"] if r.get("cost") is not None else cost(r, prices) for r in rows]
        known = [c for c in costs if c is not None]
        return {"runs": len(rows), "tokens": tok, "cost": round(sum(known), 4) if known else None}

    return {"month": tot([r for r in h if r.get("time", 0) >= month_start]), "all": tot(h)}


# --------------------------------------------------------------- estimate --

def estimate(root: Path, kind: str, model: str, prices: dict | None, heuristic: tuple[dict, dict]) -> dict:
    """Range for the next run of `kind`: from the last runs with this model if there are any,
    otherwise from the heuristic (low, high) token guesses."""
    past = [r for r in load_history(root) if r.get("kind") == kind and r.get("model") == model and r.get("ok", True)][-10:]
    if past:
        lo = min(past, key=lambda r: r["input"] + r["output"])
        hi = max(past, key=lambda r: r["input"] + r["output"])
        basis = f"your last {len(past)} run{'s' if len(past) > 1 else ''}"
        low, high = lo, hi
    else:
        low, high = heuristic
        basis = "rough estimate from the prompt size"
    out = {"basis": basis, "tokens_low": low["input"] + low["output"], "tokens_high": high["input"] + high["output"],
           "cost_low": cost(low, prices), "cost_high": cost(high, prices)}
    return out

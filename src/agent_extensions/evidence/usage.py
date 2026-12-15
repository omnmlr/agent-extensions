"""Opt-in local CLI JSONL import. No session discovery, pricing requests or model calls."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from ._input import MIB, read_file, require, strict_json

FORMATS = ("codex", "claude-code", "opencode")
_MAX = 2**53 - 1
_NON_USAGE = {
    "codex": {"thread.started", "turn.started", "item.started", "item.updated", "item.completed",
              "error", "turn.failed"},
    "claude-code": {"system", "assistant", "user", "stream_event", "tool_progress",
                    "tool_use_summary", "rate_limit_event", "auth_status", "error"},
    "opencode": {"step_start", "text", "reasoning", "tool_use", "retry", "background_wait", "error"},
}
_TERMINAL = {"codex": "turn.completed", "claude-code": "result", "opencode": "step_finish"}


def _count(value):
    require(type(value) is int and 0 <= value <= _MAX, "invalid count; expected nonnegative integer")
    return value


def _optional(value):
    return None if value is None else _count(value)


def _cost(value):
    if value is None:
        return None
    require(type(value) in (int, Decimal), "invalid reported cost")
    amount = Decimal(value)
    require(0 <= amount <= 10**9 and -30 <= amount.as_tuple().exponent <= 9, "invalid reported cost")
    return amount


@dataclass(frozen=True)
class _Row:
    inputs: int
    outputs: int
    cache_read: int | None
    cache_write: int | None
    reasoning: int | None
    cost: Decimal | None


def _decode(event, fmt):
    if fmt == "opencode":
        part = event["part"]
        tokens = part.get("tokens")
        require(isinstance(tokens, dict) and isinstance(tokens.get("cache"), dict),
                "missing OpenCode step usage")
        hits, writes = _count(tokens["cache"].get("read")), _count(tokens["cache"].get("write"))
        reasoning = _count(tokens.get("reasoning"))
        return _Row(_count(tokens.get("input")) + hits + writes,
                    _count(tokens.get("output")) + reasoning,
                    hits, writes, reasoning, _cost(part.get("cost")))

    usage = event.get("usage")
    require(isinstance(usage, dict), "missing CLI usage")
    inputs, outputs = _count(usage.get("input_tokens")), _count(usage.get("output_tokens"))
    if fmt == "codex":
        cached = _optional(usage.get("cached_input_tokens"))
        reasoning = _optional(usage.get("reasoning_output_tokens"))
        require((cached or 0) <= inputs and (reasoning or 0) <= outputs,
                "Codex subset exceeds its parent token count")
        return _Row(inputs, outputs, cached, None, reasoning, None)
    hits = _count(usage.get("cache_read_input_tokens"))
    writes = _count(usage.get("cache_creation_input_tokens"))
    return _Row(inputs + hits + writes, outputs, hits, writes, None,
                _cost(event.get("total_cost_usd")))


def _part(event, kind):
    part = event.get("part")
    require(isinstance(part, dict) and part.get("type") == kind, "invalid OpenCode part")
    for field in ("id", "sessionID", "messageID"):
        require(isinstance(part.get(field), str) and 0 < len(part[field]) <= 512,
                "missing OpenCode event identity")
    require(event.get("sessionID", part["sessionID"]) == part["sessionID"],
            "mixed OpenCode sessions")
    return part


def usage(source: Path, fmt: str, token_budget: int | None = None,
          elapsed_ms: int | None = None) -> dict:
    """Read exactly one CLI invocation. Budget flags are retrospective, never enforcement."""
    require(fmt in FORMATS, "unsupported CLI format")
    _optional(token_budget)
    if elapsed_ms is not None:
        require(_count(elapsed_ms) > 0, "expected positive elapsed_ms")
    raw = read_file(source, 16 * MIB)
    rows, seen, open_steps, finished = [], set(), set(), set()
    events = errors = retries = unrecognized = 0
    session = None
    terminal = stopped = False
    duration = None
    for line in BytesIO(raw):
        if not line.strip():
            continue
        events += 1
        require(len(line) <= 2 * MIB and events <= 50_000, "event log limits exceeded")
        event = strict_json(line)
        require(isinstance(event, dict) and isinstance(event.get("type"), str), "invalid CLI event")
        kind = event["type"]
        if fmt == "claude-code" and kind == "system" and event.get("subtype") == "init":
            require("init" not in seen and not rows, "expected one Claude Code invocation")
            seen.add("init")
        if terminal:
            terminal = False  # Trailing activity may be a truncated second invocation.
        if kind == "error" or kind == "turn.failed":
            errors += 1
        if kind == "retry":
            retries += 1
        if fmt == "opencode" and kind in ("step_start", "step_finish"):
            require(not stopped, "multiple OpenCode runs cannot be summed")
            part = _part(event, kind.replace("_", "-"))
            session = session or part["sessionID"]
            require(session == part["sessionID"] and part["id"] not in seen,
                    "duplicate OpenCode step or mixed sessions")
            seen.add(part["id"])
            require(part["messageID"] not in finished, "duplicate OpenCode message")
            if kind == "step_start":
                require(part["messageID"] not in open_steps, "duplicate OpenCode start")
                open_steps.add(part["messageID"])
                terminal = False
                continue
            finished.add(part["messageID"])
            open_steps.discard(part["messageID"])
            terminal = stopped = part.get("reason") == "stop"
        elif kind != _TERMINAL[fmt]:
            if kind not in _NON_USAGE[fmt]:
                unrecognized += 1
            if fmt == "codex" and kind in {"thread.started", "turn.started"}:
                require(kind not in seen and not rows, "expected one Codex invocation")
                seen.add(kind)
            continue
        elif rows:
            raise ValueError("duplicate result; supply exactly one CLI invocation")
        elif fmt == "claude-code":
            require(type(event.get("is_error")) is bool and isinstance(event.get("subtype"), str),
                    "invalid Claude Code result")
            duration = _optional(event.get("duration_ms"))
            terminal = event["subtype"] == "success" and not event["is_error"]
            errors += int(not terminal)
        else:
            terminal = True
        rows.append(_decode(event, fmt))

    def total(field):
        values = [getattr(row, field) for row in rows]
        if not values or None in values:
            return None
        return _count(sum(values))

    inputs, outputs = total("inputs"), total("outputs")
    tokens = _count(inputs + outputs) if rows else None
    with localcontext() as ctx:
        ctx.prec = 60
        cost = None
        if rows and all(row.cost is not None for row in rows):
            cost = format(sum(row.cost for row in rows), "f")
    covered = bool(rows and terminal and not open_steps and not errors and not unrecognized)
    over = token_budget is not None and tokens is not None and tokens > token_budget
    budget = None
    if token_budget is not None:
        budget = "exceeded" if over else "within_observed" if covered else "unknown"
    elapsed = elapsed_ms if elapsed_ms is not None else duration
    rate = round(tokens * 3_600_000 / elapsed, 2) if elapsed and covered else None
    return {
        "format": fmt, "source_sha256": sha256(raw).hexdigest(), "events": events,
        "usage_records": len(rows), "error_events": errors, "retry_events": retries,
        "unrecognized_events": unrecognized,
        "coverage": "observed" if covered else "incomplete" if rows else "unknown",
        "observed_tokens": {"total": tokens, "input": inputs, "output": outputs,
                            "cache_read": total("cache_read"), "cache_write": total("cache_write"),
                            "reasoning": total("reasoning")},
        "reported_cost_usd": cost, "billing_usd": None, "elapsed_ms": elapsed,
        "elapsed_source": "caller" if elapsed_ms is not None else "result" if duration is not None else None,
        "observed_tokens_per_hour": rate, "token_budget": token_budget, "budget": budget,
        "exit_code": 1 if over else 0 if covered else 2,
    }

"""Two gates in front of every attempt: machine load, and engine lanes that hit their quota.

Load gate. Agent CLIs are heaviest in their first minute (runtime boot, repository scan, first context). Launching
five at once on a busy machine turns a load spike into timeouts. With `max_load` set, an attempt waits (up to
`load_wait` seconds, polling every `load_poll`) until the 1-minute load average is at or under the limit; if it never
gets there the run ends `held_load`, which is a queue signal, not a failure. `max_load = "auto"` means 1.5 x CPUs.

Lane gate. An engine whose output matched a quota pattern is out for a while: every other run would hit the same
wall and burn an attempt finding out. A quota result closes that engine's lane for `lane_cooldown` seconds
(`state/lanes/<engine>.json`); runs skip closed lanes and go straight to the next engine. If every lane in the chain
is closed the run ends `held_lanes`. A lane reopens by itself when the cooldown ends, or `brief-runner lanes --open`.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


def load_limit(max_load) -> float | None:
    if max_load in (None, "", 0, "off"):
        return None
    if max_load == "auto":
        return 1.5 * (os.cpu_count() or 1)
    return float(max_load)


def load1() -> float | None:
    try:
        return os.getloadavg()[0]
    except (OSError, AttributeError):   # Windows has no load average: the gate reads as open
        return None


def wait_for_load(limit: float | None, wait: float, poll: float, say=None, getload=load1,
                  sleep=time.sleep, clock=time.time) -> tuple[bool, str]:
    """(True, '') when load is at or under the limit (now or within `wait` s); (False, why) otherwise."""
    if limit is None:
        return True, ""
    end = clock() + max(0.0, wait)
    noted = False
    while True:
        cur = getload()
        if cur is None or cur <= limit:
            return True, ""
        if clock() >= end:
            return False, f"load {cur:.1f} above max_load {limit:g} for {wait:g}s"
        if say and not noted:
            say(f"load {cur:.1f} > {limit:g}: waiting up to {wait:g}s")
            noted = True
        sleep(max(0.1, poll))


def _lane(state: Path, engine: str) -> Path:
    return Path(state) / "lanes" / f"{engine}.json"


def lane_closed_until(state: Path, engine: str, now: float | None = None) -> float | None:
    now = time.time() if now is None else now
    try:
        d = json.loads(_lane(state, engine).read_text(encoding="utf-8"))
        until = float(d.get("closed_until", 0))
    except (OSError, ValueError, TypeError):
        return None
    return until if until > now else None


def close_lane(state: Path, engine: str, seconds: float, why: str = "quota", now: float | None = None) -> float:
    now = time.time() if now is None else now
    p = _lane(state, engine)
    p.parent.mkdir(parents=True, exist_ok=True)
    until = now + max(0.0, seconds)
    p.write_text(json.dumps({"engine": engine, "closed_at": now, "closed_until": until, "why": why}), encoding="utf-8")
    return until


def open_lane(state: Path, engine: str) -> bool:
    try:
        _lane(state, engine).unlink()
        return True
    except OSError:
        return False


def lanes(state: Path, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    out = []
    for p in sorted((Path(state) / "lanes").glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        d["open"] = float(d.get("closed_until", 0)) <= now
        out.append(d)
    return out

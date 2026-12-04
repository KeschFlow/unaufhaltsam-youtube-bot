"""Small bounded A/B change in frame polling, preserving visual fairness."""
from __future__ import annotations

import json
from pathlib import Path
import re
from statistics import median
from tempfile import NamedTemporaryFile

BASELINE, CANDIDATE, TRIAL_SIZE = 80, 70, 6
ERRORS = {"technical", "timeout", "ambiguous_visual", "visible_miss", "completed"}
_ID = re.compile(r"attempt-[0-9a-f]{12}\Z")


def fresh(previous_best=None):
    return {"version": 1, "mode": "trial", "baseline": [], "candidate": [],
            "active": [], "history": [], "previous_best": previous_best}


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _pair(sample):
    return (isinstance(sample, list) and len(sample) == 2
            and _integer(sample[0], 2, 30) and _integer(sample[1], 1, 120000))


def validate(s):
    if not isinstance(s, dict) or set(s) != set(fresh()) or type(s["version"]) is not int or s["version"] != 1:
        raise ValueError("Invalid visual learning format")
    if s["mode"] not in ("trial", "baseline", "candidate"):
        raise ValueError("Invalid visual timing mode")
    if any(not isinstance(s[k], list) or len(s[k]) > TRIAL_SIZE or not all(_pair(x) for x in s[k])
           for k in ("baseline", "candidate", "active")):
        raise ValueError("Invalid visual trial samples")
    if s["mode"] == "candidate" and (
        len(s["baseline"]) != TRIAL_SIZE or len(s["candidate"]) != TRIAL_SIZE
    ):
        raise ValueError("Candidate needs completed trials")
    if s["previous_best"] is not None and not _integer(s["previous_best"], 2, 30):
        raise ValueError("Invalid previous record")
    if not isinstance(s["history"], list) or len(s["history"]) > 64:
        raise ValueError("Invalid timing history")
    for entry in s["history"]:
        if (not isinstance(entry, dict)
            or set(entry) != {"attempt", "level", "reaction_ms", "outcome", "poll_ms"}
            or not isinstance(entry["attempt"], str) or not _ID.fullmatch(entry["attempt"])
            or entry["outcome"] not in ERRORS or entry["poll_ms"] not in (BASELINE, CANDIDATE)
            or (entry["level"] is not None and not _integer(entry["level"], 2, 30))
            or (entry["reaction_ms"] is not None and not _integer(entry["reaction_ms"], 1, 120000))):
            raise ValueError("Invalid timing history entry")
    return s


def load(path):
    if not path.exists():
        return fresh()
    return validate(json.loads(path.read_text(encoding="utf-8")))


def select(s):
    if s["mode"] == "candidate":
        return CANDIDATE
    if s["mode"] == "baseline":
        return BASELINE
    return BASELINE if len(s["baseline"]) <= len(s["candidate"]) else CANDIDATE


def record(s, poll_ms, attempt_id, score=None, events=(), error=None):
    if not _ID.fullmatch(attempt_id) or any(row["attempt"] == attempt_id for row in s["history"]):
        return False
    if poll_ms != select(s):
        return False
    first = next((e for e in events if e.get("type") == "visual_choice"
                  and e.get("round") == 0 and e.get("poll_ms") == poll_ms), {})
    reaction = first.get("reaction_ms")
    level = score if _integer(score, 2, 30) else None
    outcome = error or ("visible_miss" if any(e.get("type") == "visible_miss" for e in events) else "completed")
    s["history"] = (s["history"] + [{
        "attempt": attempt_id, "level": level, "reaction_ms": reaction if _integer(reaction, 1, 120000) else None,
        "outcome": outcome, "poll_ms": poll_ms,
    }])[-64:]
    if level is not None and not error:
        s["previous_best"] = max(level, s["previous_best"] or level)
    sample = [level, first.get("round_elapsed_ms")]
    if error or not _pair(sample):
        if poll_ms == CANDIDATE:
            s["mode"] = "baseline"
        return True
    if s["mode"] == "baseline":
        return True
    if s["mode"] == "candidate":
        s["active"] = (s["active"] + [sample])[-3:]
        if len(s["active"]) == 3 and median(x[0] for x in s["active"]) < median(x[0] for x in s["baseline"]):
            s["mode"] = "baseline"
        return True
    bucket = s["baseline"] if poll_ms == BASELINE else s["candidate"]
    if len(bucket) < TRIAL_SIZE:
        bucket.append(sample)
    base, trial = s["baseline"], s["candidate"]
    if len(base) == len(trial) == TRIAL_SIZE:
        ok = (median(x[0] for x in trial) >= median(x[0] for x in base)
              and min(x[0] for x in trial) >= min(x[0] for x in base)
              and median(x[1] for x in trial) <= median(x[1] for x in base) - 20)
        s["mode"] = "candidate" if ok else "baseline"
    return True


def read_events(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def save(path, state):
    validate(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
            temp = Path(out.name)
            json.dump(state, out, separators=(",", ":"), allow_nan=False)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)

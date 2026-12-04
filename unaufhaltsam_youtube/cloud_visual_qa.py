"""Draft-only, bounded visual QA. No imports from or access to the publisher."""
from __future__ import annotations

import json
import os
from pathlib import Path
from statistics import median
from time import monotonic
from uuid import uuid4

from . import visual_learning as learning
from .bot_runner import BrowserGameError, run_bot
from .config import Config


def main():
    if (os.getenv("GITHUB_EVENT_NAME") != "pull_request"
            or os.getenv("PUBLISH_MODE") != "dry_run"
            or os.getenv("VISUAL_TIMING_LEARNING") != "1"
            or os.getenv("EDDIE_PROTECTED") != "TRUE"):
        raise SystemExit("Draft pull-request dry-run only")
    for item in ("YOUTUBE_TOKEN_FILE", "YOUTUBE_CLIENT_SECRET_FILE"):
        candidate = os.environ.get(item)
        if not candidate or Path(candidate).exists():
            raise SystemExit("QA credentials guard failed")
    config = Config.from_env()
    runtime = Path(os.environ["RUNNER_TEMP"]).resolve()
    if not config.output_dir.resolve().is_relative_to(runtime):
        raise SystemExit("QA outputs must stay on the runner")
    state_path = config.output_dir / "learning" / "visual-timing-v1.json"
    if state_path.exists():
        raise SystemExit("QA requires a fresh, runner-local learning state")
    started = monotonic()
    failures = 0
    verified = 0
    for _ in range(14):
        if monotonic() - started > 390:
            break
        attempt = "attempt-" + uuid4().hex[:12]
        try:
            result = run_bot(config, attempt)
        except BrowserGameError as exc:
            detail = str(exc)
            # Never continue after blocked/unknown mutations, client failures or missing prerequisites.
            if "fehlgeschlagen (1)" not in detail or "FAIRNESS_FAIL:" not in detail:
                raise
            print(f"QA_ABSTAIN {attempt}", flush=True)
            failures += 1
        else:
            if not (result.fairness_passed and result.leaderboard_untouched):
                raise SystemExit("Fairness or ranking protection failed")
            row = learning.load(state_path)["history"][-1]
            if row["attempt"] != attempt or row["level"] != result.reached_boxes or not row["reaction_ms"]:
                raise SystemExit("Attempt did not produce checked learning evidence")
            verified += 1
            print(f"QA_VERIFIED {attempt} boxes={row['level']} poll_ms={row['poll_ms']} reaction_ms={row['reaction_ms']}", flush=True)
        s = learning.load(state_path)
        if s["mode"] != "trial":
            break
    s = learning.load(state_path)
    base, trial = s["baseline"], s["candidate"]
    def stats(bucket):
        return {"n": len(bucket), "min_level": min((x[0] for x in bucket), default=None),
                "median_level": median([x[0] for x in bucket]) if bucket else None,
                "median_first_choice_ms": median([x[1] for x in bucket]) if bucket else None}
    print("VISUAL_QA_RESULT", json.dumps({
        "verified": verified, "visual_abstentions": failures,
        "baseline": stats(base), "candidate": stats(trial), "decision": s["mode"],
        "youtube_uploads": 0,
    }), flush=True)
    if len(base) != learning.TRIAL_SIZE or len(trial) != learning.TRIAL_SIZE:
        raise SystemExit("Learning comparison not proven: insufficient fair samples")


if __name__ == "__main__":
    main()

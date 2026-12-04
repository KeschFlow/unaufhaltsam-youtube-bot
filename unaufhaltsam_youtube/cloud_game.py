"""Hydrate private game-only state and run one bounded scheduled session."""
from __future__ import annotations

from datetime import UTC, datetime
import json
import os

from . import visual_learning
from .autopilot import run_worker
from .cloud_publication_state import CloudPublicationState
from .cloud_youtube import verify_cloud_identity
from .config import Config
from .instance_lock import autopilot_lock

_GAME_URL = "https://focus-system-unaufhaltsam.github.io/eddie/"


def main():
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("UNAUFHALTSAM_CLOUD") != "1":
        raise RuntimeError("Only allowed in the guarded GitHub Actions lane")
    config = Config.from_env()
    if (config.game_url != _GAME_URL or config.publish_mode != "public"
        or config.max_uploads_per_day != 1 or config.max_runs_per_day > 3
        or os.getenv("ANALYTICS_MODE") != "dry_run"):
        raise RuntimeError("Unsafe game lane configuration")
    now = datetime.now(UTC)
    if now.hour == 23:
        raise RuntimeError("The live game lane is disabled near UTC midnight")
    state = CloudPublicationState.from_env()
    ledger, _ = state.require_ready(now.date().isoformat())
    if now.date().isoformat() in ledger["entries"]:
        print("Already published for this UTC day; no second run started.")
        return
    _, verified_id = verify_cloud_identity()
    if verified_id != state.channel_id:
        raise RuntimeError("Game authorization and state channels differ")
    timing, sha = state.read_learning()
    visual_learning.validate(timing)
    timing_path = config.output_dir / "learning" / "visual-timing-v1.json"
    with autopilot_lock(config.output_dir):
        visual_learning.save(timing_path, timing)
        os.environ["VISUAL_TIMING_LEARNING"] = "1"
        os.environ["UNAUFHALTSAM_PRIOR_BEST"] = (
            "" if timing["previous_best"] is None else str(timing["previous_best"])
        )
        try:
            results = run_worker(config)
        finally:
            updated = visual_learning.load(timing_path)
            if updated != timing:
                state.save_learning(updated, sha)
        confirmed, _ = state.require_ready(now.date().isoformat())
        entry = confirmed["entries"].get(now.date().isoformat(), {})
        print(json.dumps({"attempts": len(results), "publication": entry.get("status", "none")}))
        if entry.get("status") != "published":
            raise RuntimeError("No verified public upload; keep current publishing cutover state")


if __name__ == "__main__":
    main()

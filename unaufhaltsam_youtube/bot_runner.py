"""Python wrapper around the Playwright/Chromium runner."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from . import visual_learning
from .config import Config
from .models import RunResult


class BrowserGameError(RuntimeError):
    pass


def run_bot(config: Config, attempt_id: str) -> RunResult:
    if config.strategy != "visual_v1":
        raise BrowserGameError("FAIRNESS_FAIL: DOM-Identitaetsstrategie gesperrt")
    recordings = config.output_dir / "recordings"
    recordings.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).with_name("browser_runner.mjs")
    command = [
        "node", str(script), f"--attempt={attempt_id}", f"--output={recordings}",
        f"--url={config.game_url}", f"--timeout={config.run_timeout_seconds}",
        f"--strategy={config.strategy}",
    ]
    learning_path = config.output_dir / "learning" / "visual-timing-v1.json"
    learning = visual_learning.load(learning_path) if os.getenv("VISUAL_TIMING_LEARNING") == "1" else None
    poll = visual_learning.select(learning) if learning is not None else visual_learning.BASELINE
    command.append(f"--poll-ms={poll}")

    def record(*, result=None, error=None):
        if learning is None:
            return
        if result is None:
            events_path = recordings / f"{attempt_id}-evidence" / "events.jsonl"
            # Unvalidated evidence is diagnostic only; it cannot change the measured score.
            events = visual_learning.read_events(events_path) if events_path.is_file() else []
        else:
            events = visual_learning.read_events(result.evidence_path)
        if visual_learning.record(learning, poll, attempt_id,
                                  score=result.reached_boxes if result else None, events=events, error=error):
            visual_learning.save(learning_path, learning)

    try:
        process = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8",
            timeout=config.run_timeout_seconds + 90, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        record(error="timeout")
        raise BrowserGameError(
            f"Browser-Runner hat das Zeitlimit von "
            f"{config.run_timeout_seconds + 90} Sekunden ueberschritten"
        ) from exc
    if process.returncode != 0:
        record(error="ambiguous_visual" if "FAIRNESS_FAIL" in process.stderr else "technical")
        raise BrowserGameError(
            f"Browser-Runner fehlgeschlagen ({process.returncode}): "
            f"{process.stderr[-2000:]}"
        )
    diagnostic_log = config.output_dir / "logs" / "browser-runner.jsonl"
    diagnostic_log.parent.mkdir(parents=True, exist_ok=True)
    if process.stderr:
        with diagnostic_log.open("a", encoding="utf-8") as log:
            log.write(process.stderr)
    try:
        payload = json.loads(process.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        record(error="technical")
        raise BrowserGameError(f"Ungueltige Runner-Ausgabe: {process.stdout[-1000:]}") from exc
    result = RunResult.from_dict(payload)
    try:
        result.validate()
    except ValueError:
        record(error="ambiguous_visual")
        raise
    record(result=result)
    log_path = config.output_dir / "logs" / "bot-runs.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(result.as_dict(), ensure_ascii=False) + "\n")
    return result

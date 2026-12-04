import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from unaufhaltsam_youtube.cloud_publication_state import CloudPublicationState, CloudStateError
from unaufhaltsam_youtube.instance_lock import AutopilotAlreadyRunning, autopilot_lock
from unaufhaltsam_youtube import visual_learning as v


class StateTest(unittest.TestCase):
    def setUp(self):
        self.day = datetime.now(UTC).date().isoformat()
        self.channel = "UC" + "a" * 22
        self.doc = {"version": 1, "channel_id": self.channel,
                    "seed": {"source": "beelink-reviewed", "cutover_utc_day": self.day}, "entries": {}}
        self.s = CloudPublicationState("owner/private-game-state", "token", "main", self.channel)
        self.sha = "a" * 64

    def test_reserve_then_confirm_and_block_second_candidate(self):
        with patch.object(self.s, "_get", side_effect=lambda name: (self.doc, "a" * 40)), patch.object(
            self.s, "_put", return_value="b" * 40
        ):
            nonce = self.s.reserve(self.day, self.sha)
            self.assertEqual(self.doc["entries"][self.day]["status"], "reserved")
            with self.assertRaisesRegex(CloudStateError, "Unresolved"):
                self.s.reserve(self.day, "b" * 64)
            self.s.mark_published(self.day, self.sha, "x" * 11, nonce)
            with self.assertRaisesRegex(CloudStateError, "already published"):
                self.s.reserve(self.day, "b" * 64)

    def test_old_ambiguous_reservation_blocks_a_new_day(self):
        old = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
        self.doc["entries"][old] = {
            "status": "reserved", "candidate_sha256": self.sha, "video_id": None, "reservation": "d" * 32,
        }
        with patch.object(self.s, "_get", return_value=(self.doc, "a" * 40)), patch.object(self.s, "_put") as put:
            with self.assertRaisesRegex(CloudStateError, "Unresolved"):
                self.s.reserve(self.day, "b" * 64)
            put.assert_not_called()

    def test_rejects_public_repo_and_missing_seed(self):
        with patch.object(self.s, "_request", return_value={"visibility": "public"}):
            with self.assertRaisesRegex(CloudStateError, "not verified private"):
                self.s.require_ready(self.day)
        self.doc.pop("seed")
        with patch.object(self.s, "_get", return_value=(self.doc, "a" * 40)):
            with self.assertRaisesRegex(CloudStateError, "schema"):
                self.s.require_ready(self.day)

    def test_process_lock_does_not_allow_a_second_writer(self):
        with TemporaryDirectory() as d:
            with autopilot_lock(Path(d)):
                with self.assertRaises(AutopilotAlreadyRunning):
                    with autopilot_lock(Path(d)):
                        self.fail("accepted second writer")


class LearningTest(unittest.TestCase):
    def add(self, s, index, level, elapsed):
        poll = v.select(s)
        v.record(s, poll, f"attempt-{index:012x}", level, [{
            "type": "visual_choice", "round": 0, "poll_ms": poll, "reaction_ms": 173,
            "round_elapsed_ms": elapsed,
        }])

    def test_learns_only_if_no_score_regression_and_rolls_back(self):
        for trial_score, expected in ((10, 70), (9, 80)):
            s = v.fresh(previous_best=12)
            for i in range(12):
                baseline = v.select(s) == 80
                self.add(s, i, 10 if baseline else trial_score, 1000 if baseline else 950)
            self.assertEqual(v.select(s), expected)
            self.assertEqual(s["previous_best"], 12)
            if expected == 70:
                v.record(s, 70, "attempt-fffffff00001", error="timeout")
                self.assertEqual(v.select(s), 80)
                self.assertEqual(s["history"][-1]["outcome"], "timeout")

import test from "node:test";
import assert from "node:assert/strict";
import { classifyFirebaseRequest as classify } from "../unaufhaltsam_youtube/firebase_guard.mjs";

const firestore = "https://firestore.googleapis.com";
const listen = firestore + "/google.firestore.v1.Firestore/Listen/channel";
test("authentication and ranking read traffic are blocked without treating them as game writes", () => {
  assert.equal(classify("POST", "https://identitytoolkit.googleapis.com/v1/accounts:signUp?key=redacted"), "firebase_auth_disabled");
  assert.equal(classify("POST", listen + "?SID=redacted"), "firebase_rank_read_disabled");
  assert.equal(classify("GET", "https://example.firebaseio.com/score.json"), "firebase_rank_read_disabled");
});
test("rank mutations and unfamiliar non-read requests remain fail-closed", () => {
  for (const route of [firestore + "/v1/projects/game/databases/(default)/documents:commit",
      firestore + "/google.firestore.v1.Firestore/Write/channel", listen + "-unexpected",
      "https://example.firebaseio.com/score.json"]) {
    assert.equal(classify("POST", route), "leaderboard_write_blocked");
  }
  assert.equal(classify("GET", firestore + "/google.firestore.v1.Firestore/Write/channel"), "leaderboard_write_blocked");
  assert.equal(classify("PATCH", firestore + "/v1/projects/game/documents/scores/example"), "leaderboard_write_blocked");
  assert.equal(classify("DELETE", firestore + "/v1/projects/game/documents/scores/example"), "leaderboard_write_blocked");
});
test("public game resources are not blocked", () => {
  assert.equal(classify("GET", "https://focus-system-unaufhaltsam.github.io/eddie/"), null);
  assert.equal(classify("GET", "https://www.gstatic.com/firebasejs/9.22.0/firebase-app-compat.js"), null);
});

"""Private, compare-and-swap cloud ledger. Never retry an ambiguous upload."""
import base64
from datetime import UTC, date, datetime
import json
import os
import re
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

_LEDGER = "youtube-publication-state.json"
_LEARNING = "visual-timing-v1.json"
_MAX = 1_500_000


class CloudStateError(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _match(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _day(value):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise CloudStateError("Invalid publication date")


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise CloudStateError("Duplicate JSON key")
        result[key] = value
    return result


class CloudPublicationState:
    def __init__(self, repository, token, branch, channel_id):
        if not (
            _match(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*", repository)
            and _match(r"[A-Za-z0-9][A-Za-z0-9_-]*", branch)
            and _match(r"UC[A-Za-z0-9_-]{22}", channel_id)
            and _match(r"[A-Za-z0-9_]+", token)
        ):
            raise CloudStateError("Missing or invalid private state configuration")
        if repository.lower() == os.getenv("GITHUB_REPOSITORY", "").lower():
            raise CloudStateError("State must be kept in the separate private game repository")
        self.repository, self._token, self.branch, self.channel_id = repository, token, branch, channel_id
        self._opener = build_opener(_NoRedirect())

    @classmethod
    def from_env(cls):
        return cls(os.getenv("YOUTUBE_STATE_REPOSITORY"), os.getenv("YOUTUBE_STATE_TOKEN"),
                   os.getenv("YOUTUBE_STATE_BRANCH", "main"), os.getenv("YOUTUBE_STATE_CHANNEL_ID"))

    def _request(self, method, suffix="", body=None):
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"}
        data = None if body is None else json.dumps(body).encode()
        try:
            url = f"https://api.github.com/repos/{self.repository}{suffix}"
            with self._opener.open(Request(url, data, headers, method=method), timeout=15) as result:
                payload = result.read(_MAX + 1)
            if len(payload) > _MAX:
                raise ValueError("state response too large")
            return json.loads(payload, object_pairs_hook=_unique)
        except (URLError, OSError, ValueError):
            raise CloudStateError(f"Private state {method} failed; verify state before retrying") from None

    def _get(self, name):
        repo = self._request("GET")
        if not isinstance(repo, dict) or repo.get("visibility") != "private" or str(
            repo.get("full_name", "")
        ).lower() != self.repository.lower():
            raise CloudStateError("State repository is not verified private")
        blob = self._request("GET", f"/contents/{name}?" + urlencode({"ref": self.branch}))
        if not isinstance(blob, dict) or blob.get("type") != "file" or blob.get("encoding") != "base64" or not _match(
            r"[0-9a-f]{40}", blob.get("sha")
        ):
            raise CloudStateError("Seeded state not found or invalid")
        try:
            raw = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
            return json.loads(raw, object_pairs_hook=_unique), blob["sha"]
        except (KeyError, AttributeError, ValueError):
            raise CloudStateError("Invalid seeded state JSON") from None

    def _put(self, name, data, sha):
        raw = (json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
        if len(raw) > _MAX // 2:
            raise CloudStateError("State file exceeds limit")
        result = self._request("PUT", f"/contents/{name}", {
            "sha": sha, "branch": self.branch, "message": f"Update {name}",
            "content": base64.b64encode(raw).decode(),
        })
        result_sha = (result.get("content") or {}).get("sha") if isinstance(result, dict) else None
        if not _match(r"[0-9a-f]{40}", result_sha):
            raise CloudStateError("Ambiguous state write; verify state before retrying")
        return result_sha

    def _validate(self, doc):
        if not isinstance(doc, dict) or set(doc) != {"version", "channel_id", "seed", "entries"} or (
            type(doc["version"]) is not int or doc["version"] != 1 or doc["channel_id"] != self.channel_id
        ):
            raise CloudStateError("Ledger schema or channel binding mismatch")
        seed = doc["seed"]
        if not isinstance(seed, dict) or set(seed) != {"source", "cutover_utc_day"} or seed["source"] not in (
            "beelink-reviewed", "verified-new-channel"
        ):
            raise CloudStateError("Reviewed cutover seed is required")
        cutover = _day(seed["cutover_utc_day"])
        if not isinstance(doc["entries"], dict) or len(doc["entries"]) > 4000:
            raise CloudStateError("Invalid publication entries")
        seen = {"candidate_sha256": set(), "video_id": set(), "reservation": set()}
        for day, entry in doc["entries"].items():
            _day(day)
            if not isinstance(entry, dict) or set(entry) != {"status", *seen}:
                raise CloudStateError("Invalid publication entry")
            old = day < cutover and entry["status"] == "published"
            if entry["status"] not in {"reserved", "published"}:
                raise CloudStateError("Invalid publication status")
            if entry["status"] == "reserved":
                video_valid = entry["video_id"] is None
            else:
                video_valid = _match(r"[A-Za-z0-9_-]{11}", entry["video_id"])
            if not video_valid or not (old and entry["candidate_sha256"] is None or _match(
                r"[0-9a-f]{64}", entry["candidate_sha256"]
            )) or not (old and entry["reservation"] is None or _match(r"[0-9a-f]{32}", entry["reservation"])):
                raise CloudStateError("Invalid publication identity")
            for key, values in seen.items():
                item = entry[key]
                if item is not None:
                    if item in values:
                        raise CloudStateError("Duplicate publication identity")
                    values.add(item)
        return cutover

    def require_ready(self, utc_day):
        if _day(utc_day) != datetime.now(UTC).date().isoformat():
            raise CloudStateError("Day must be current UTC day")
        doc, sha = self._get(_LEDGER)
        if utc_day < self._validate(doc):
            raise CloudStateError("Cutover day has not arrived")
        if any(e["status"] == "reserved" for e in doc["entries"].values()):
            raise CloudStateError("Unresolved upload; verify YouTube before any retry")
        return doc, sha

    def reserve(self, utc_day, candidate_sha256):
        if not _match(r"[0-9a-f]{64}", candidate_sha256):
            raise CloudStateError("Invalid video hash")
        doc, sha = self.require_ready(utc_day)
        if utc_day in doc["entries"] or any(
            x["candidate_sha256"] == candidate_sha256 for x in doc["entries"].values()
        ):
            raise CloudStateError("Day or exact video already published")
        nonce = uuid4().hex
        doc["entries"][utc_day] = {
            "status": "reserved", "candidate_sha256": candidate_sha256,
            "video_id": None, "reservation": nonce,
        }
        self._validate(doc)
        if self._put(_LEDGER, doc, sha) == sha:
            raise CloudStateError("Reservation was not recorded")
        return nonce

    def mark_published(self, utc_day, candidate_sha256, video_id, reservation):
        doc, sha = self._get(_LEDGER)
        self._validate(doc)
        expected = {"status": "reserved", "candidate_sha256": candidate_sha256,
                    "video_id": None, "reservation": reservation}
        if doc["entries"].get(_day(utc_day)) != expected:
            raise CloudStateError("Upload outcome does not match the durable reservation")
        doc["entries"][utc_day] = {**expected, "status": "published", "video_id": video_id}
        self._validate(doc)
        if self._put(_LEDGER, doc, sha) == sha:
            raise CloudStateError("Publication outcome was not recorded")

    def read_learning(self):
        data, sha = self._get(_LEARNING)
        if not isinstance(data, dict):
            raise CloudStateError("Invalid visual learning state")
        return data, sha

    def save_learning(self, data, sha):
        if not isinstance(data, dict) or not _match(r"[0-9a-f]{40}", sha):
            raise CloudStateError("Invalid visual learning state")
        self._put(_LEARNING, data, sha)

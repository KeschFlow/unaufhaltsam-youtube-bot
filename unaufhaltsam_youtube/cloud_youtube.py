"""Non-interactive OAuth and pre-upload identity checks for the isolated game lane."""
from __future__ import annotations

import os
import re

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from .auth import YOUTUBE_UPLOAD_SCOPE
from .paths import token_file

READ_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
SCOPES = (YOUTUBE_UPLOAD_SCOPE, READ_SCOPE)
CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}\Z")


def verify_cloud_identity():
    expected = os.getenv("UNAUFHALTSAM_YOUTUBE_CHANNEL_ID", "")
    protected = os.getenv("EDDIE_PROTECTED_YOUTUBE_CHANNEL_ID", "")
    if (
        os.getenv("EDDIE_PROTECTED") != "TRUE"
        or not CHANNEL_ID.fullmatch(expected)
        or not CHANNEL_ID.fullmatch(protected)
        or expected == protected
    ):
        raise RuntimeError("Cloud upload blocked: specify separate game and protected Eddie channel IDs")
    try:
        # Never try a local OAuth server on a headless runner. Fresh consent is only
        # needed once to authorize this specific game channel with these two scopes.
        credentials = Credentials.from_authorized_user_file(token_file(), list(SCOPES))
        if not credentials.refresh_token:
            raise ValueError("Missing refresh credential")
        credentials.refresh(Request())
        granted = getattr(credentials, "granted_scopes", None)
        if granted is not None and not set(SCOPES).issubset(granted):
            raise ValueError("Missing channel verification scope")
        youtube = build("youtube", "v3", credentials=credentials, cache_discovery=False)
        channels = youtube.channels().list(part="id", mine=True, maxResults=50).execute()
    except Exception as exc:
        raise RuntimeError("Cloud upload blocked: unable to verify the game OAuth credentials") from exc
    if [item.get("id") for item in channels.get("items", [])] != [expected] or channels.get("nextPageToken"):
        raise RuntimeError("Cloud upload blocked: OAuth did not resolve to the one game channel")
    return credentials, expected


def assert_cloud_upload(response: dict, expected: str) -> None:
    if (
        response.get("snippet", {}).get("channelId") != expected
        or response.get("status", {}).get("privacyStatus") != "public"
    ):
        raise RuntimeError("Upload outcome is unconfirmed: verify the game channel and public visibility before retrying")

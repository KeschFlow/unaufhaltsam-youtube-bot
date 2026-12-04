import os
import unittest
from unittest.mock import patch

from unaufhaltsam_youtube.cloud_youtube import SCOPES, assert_cloud_upload, verify_cloud_identity

GAME = "UC" + "g" * 22
EDDIE = "UC" + "e" * 22
ENV = {
    "EDDIE_PROTECTED": "TRUE",
    "EDDIE_PROTECTED_YOUTUBE_CHANNEL_ID": EDDIE,
    "UNAUFHALTSAM_YOUTUBE_CHANNEL_ID": GAME,
}


class CloudYouTubeTest(unittest.TestCase):
    def test_exact_two_scopes_only_for_cloud(self):
        self.assertEqual(set(SCOPES), {
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.readonly",
        })


    def test_refuses_same_channel_before_oauth(self):
        with patch.dict(os.environ, {**ENV, "UNAUFHALTSAM_YOUTUBE_CHANNEL_ID": EDDIE}), patch(
            "unaufhaltsam_youtube.cloud_youtube.Credentials"
        ) as credentials:
            with self.assertRaisesRegex(RuntimeError, "separate"):
                verify_cloud_identity()
            credentials.from_authorized_user_file.assert_not_called()

    def test_refuses_oauth_identity_of_eddie(self):
        with patch.dict(os.environ, ENV), patch(
            "unaufhaltsam_youtube.cloud_youtube.Credentials"
        ) as credentials, patch("unaufhaltsam_youtube.cloud_youtube.build") as build:
            credentials.from_authorized_user_file.return_value.granted_scopes = SCOPES
            build.return_value.channels.return_value.list.return_value.execute.return_value = {
                "items": [{"id": EDDIE}]
            }
            with self.assertRaisesRegex(RuntimeError, "one game channel"):
                verify_cloud_identity()

    def test_confirms_only_public_upload_on_game_channel(self):
        assert_cloud_upload({"snippet": {"channelId": GAME}, "status": {"privacyStatus": "public"}}, GAME)
        with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
            assert_cloud_upload({"snippet": {"channelId": GAME}, "status": {"privacyStatus": "private"}}, GAME)

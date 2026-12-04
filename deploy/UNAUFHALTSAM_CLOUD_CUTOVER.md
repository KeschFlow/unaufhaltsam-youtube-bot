# UNAUFHALTSAM Cloud migration

This workflow is independent of Eddie’s World, Buffer and the Facebook scheduler. A pull request or a manual run with `live: false` performs one visual attempt with no upload rights. It does not read or write production state. GitHub Actions live publishing stays disabled unless the repository variable `UNAUFHALTSAM_CLOUD_LIVE` is set to `1`. No new paid runner or service is required by this workflow; use the standard GitHub-hosted runner in this public source repository.

## Repository setup and safe handover

1. Configure repository variables `UNAUFHALTSAM_YOUTUBE_CHANNEL_ID`, `EDDIE_PROTECTED_YOUTUBE_CHANNEL_ID` and `UNAUFHALTSAM_STATE_REPOSITORY`. The two YouTube channel IDs must be different. The authenticated channel must resolve to the game channel before any upload. Keep analytics in dry-run.
2. Keep the two GitHub Actions secrets in the source repo: `UNAUFHALTSAM_YOUTUBE_OAUTH_JSON` (authorized-user JSON for the **game channel** with refresh token and scopes `youtube.upload` + `youtube.readonly`) and `UNAUFHALTSAM_STATE_TOKEN` (fine-grained token limited to Contents Read/Write on the separate private game-state repository). A token for the existing upload-only Windows runner cannot verify identity there without new read-only consent. Do not copy secrets into plans, commits, chat, logs, or the state repository.
3. After successful Linux dry run and **before** the first cloud upload, finish any in-flight Windows upload and disconnect the old publisher (disable its scheduled task or its public upload mode). Export/reconcile only confirmed dates/video IDs and the best verified visual score from the old workflow, not the database or OAuth files in public. The cutover UTC date must be later than the last possible Windows publication day. Keep one writer only.
4. Seed the private state repository’s default `main` branch with `youtube-publication-state.json` and `visual-timing-v1.json` (schemas below). Keep the live variable unset until the first eligible cutover day, then dispatch the job. Verify the only new video is public on the game channel. If any upload is uncertain, reconcile the reserved entry against YouTube before another attempt. Do not blindly retry or start the old publisher in parallel.

## State formats

Publication state: `{"version":1,"channel_id":"<game-channel-id>","seed":{"source":"beelink-reviewed","cutover_utc_day":"<first-allowed-UTC-date>"},"entries":{}}`. Populate historical date keys with `{"status":"published","candidate_sha256":null,"video_id":"<confirmed-id>","reservation":null}`; include a confirmed file hash if available.

Visual timing state: `{"version":1,"mode":"trial","baseline":[],"candidate":[],"active":[],"history":[],"previous_best":null}`. Supply the verified prior best if one exists. Learning tests only 80 ms vs 70 ms screen polling. The faster setting must beat the baseline on first-round time without lower scores; it rolls back on technical failure or lower scores. The measured reaction time is screen capture to click, not a game-state timer. The latest 64 attempts store only score, timing, outcome and generated attempt ID. No private recordings, account data, or credentials are written to the state repository.

The first live configuration makes at most three attempts per session and a maximum of one upload per UTC day; the existing 10-box publish threshold is unchanged. Normal Eddie videos, Buffer queues and existing game rankings are not modified.

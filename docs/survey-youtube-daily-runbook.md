# Survey YouTube daily operations (JP/US)

Status: guarded implementation candidate; no publication until the release evidence is confirmed.

## Scope
Only the existing survey V2.1 asset run 48931267382 (artifact 16598248407).
No changes to Instagram, TikTok, Daymark or Zodiac workflows. No paid ads or fallback to a different channel.
JP and US credentials use existing config/account_namespaces.json and AD_YOUTUBE_*_JP/US.
JP expected channel UC4n0nR7IBwN1KKr9T32RP_w. US remains unpinned until owner verifies the advertising channel ID; vidIQ connection alone is not proof.
The existing social ledger at data/social_post_ledger.json on codex/survey-jp-social-preflight-20261214 is authoritative for both existing and new survey YouTube paths. Rows use market/channel/asset hash and exact shared idempotency formula. A separate workflow file shares the existing concurrency group.

## Activation (one-time, not a daily operation)
- Verify both current language-specific public intake and the general survey contact/privacy route (a purchase-only disclosure form is not sufficient). Retention and admin/Turnstile evidence must be documented by the owner. Do not set SURVEY_RELEASE_VERIFIED based solely on the HTTP response.
- Verify each OAuth project's consent publishing state (Production or appropriate verified Internal state), quota and correct channel identity. Refresh tokens and client secrets never appear in logs or files. JP existing refresh works; do not rotate without reason. US requires only missing AD_YOUTUBE_CLIENT_ID_US, AD_YOUTUBE_CLIENT_SECRET_US, AD_YOUTUBE_REFRESH_TOKEN_US and a separately confirmed expected_channel_id in config.
- Add/verify the language-specific clickable channel profile URL in YouTube Studio; Shorts descriptions/comments URLs are not clickable. JP: survey base ?lang=ja&campaign=direct; US: ?lang=en&campaign=direct. QR is per creative. Do not assert that profile links work without viewing them.
- Only once verified, use repository Actions variables SURVEY_RELEASE_VERIFIED=true, SURVEY_YOUTUBE_OAUTH_PRODUCTION_JP/US=true, SURVEY_YOUTUBE_PROFILE_LINK_VERIFIED_JP/US=true, SURVEY_YOUTUBE_AUTO_ENABLED_JP/US=true for the relevant market. Unknown/blank remains a hold. Do not expose any Secret values.
- Merge tested workflow to main. Daily cron 17 0 * * * UTC (09:17 JST). Manual dispatch market=jp/us/both, mode=plan/publish. Branch pushes and main pushes are plan-only; schedule or explicit main dispatch is the only live trigger. GitHub scheduler may delay execution; public repository schedules can be disabled after 60 days of inactivity.

## Publication and reconciliation
Scan all upload playlist pages (bounded; incomplete scans hold). Choose at most one unused creative per channel per 24 hours. CAS reserve in durable ledger before insert. Resumable upload with zero retries on uncertain writes. Record video ID before checking processing; native marker, title and campaign URL guard against repeats. A crash with no recorded ID remains reserved/unknown unless exactly one native marker matches. Never create a second post to fix uncertainty. Verify exact channel, processed/succeeded, public status, and unauthenticated YouTube oEmbed title before marking PUBLISHED. oEmbed is an independent public endpoint, not a full playback/region availability check. If it does not confirm, leave CREATED and reconcile next run. Failed/private/incomplete results do not count as public. On exhaustion, no further uploads; existing videos are reconciled and public metrics refreshed.

## Metrics and retention
The runner records public view/like/comment counts in 7-day Actions artifacts only (no permanent statistical Git history). Read-only audit reports Analytics scope availability; reach and retention require an appropriate private Analytics destination, not public logs. Do not publish private Analytics or D1 raw records. Survey D1 aggregates should exclude is_test=1 and known test comment QA-20261214-TEST; current campaign fields do not identify platform or account. No fabricated flow count or conversion rate. No new paid quota.
The source artifact is temporary: current expiry 2027-03-12. If it expires before all clips are published, fail closed and restore the same hashes through an approved cloud source, not new generation. Existing posted-video reconciliation does not require the artifact.

## References
- https://developers.google.com/youtube/data/revision_history (Nov 2, 2026: unverified project private-only policy removed; actual video status still must be checked)
- https://developers.google.com/identity/protocols/oauth2 (External Testing refresh token expiry normally 7 days)
- https://developers.google.com/youtube/data/getting-started (default quota; actual project limits via Cloud Console)
- https://support.google.com/youtube/answer/13748639 (Shorts external links)
- https://support.google.com/youtube/answer/2657964 (channel profile links)
- https://developers.google.com/youtube/terms/developer-policies (data refresh/deletion)
- https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule

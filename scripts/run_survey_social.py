"""Prepare and optionally publish one approved V2.1 survey video per target.

Push jobs are read-only. Live execution requires a manual invocation, verified
release gate, current live public config, strict account identity, and a
durable reservation before any external write. No uncertain submission retry.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.actions_zernio import ActionsZernioClient
from core.social_post_ledger import GitHubSocialPostLedger, ledger_policy_state
from core.social_posting_policy import idempotency_key
from scripts.reconcile_advertising_social_posts import resolve_advertising_account, build_reconciliation_result, _extract_post

BASE = "https://question-for-market-production.lingering-salad-74bc.workers.dev/"
PRIVACY = "https://namidata-lab-public.lingering-salad-74bc.workers.dev/legal/disclosure-request"
LANES = {"ja": ("JP", ("jp-female", "jp-male")), "en": ("US", ("en-female", "en-male"))}
BRANCH = "codex/survey-jp-social-preflight-20261214"


def hold(reason):
    raise RuntimeError("HOLD_" + reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_media(folder, campaign, language):
    q = json.loads((folder / "quality-report.json").read_text(encoding="utf-8"))
    if q.get("version") != "2.1" or q.get("posting_performed") is not False:
        hold("WRONG_BUILD")
    rows = [v for v in q["videos"] if v["campaign"] == campaign]
    if len(rows) != 1:
        hold("MEDIA_MANIFEST")
    v = rows[0]
    p = folder / (campaign + ".mp4")
    if v["file"] != p.name or digest(p) != v["sha256"]:
        hold("MEDIA_HASH")
    if (v["width"], v["height"], v["video_codec"], v["audio_codec"]) != (1080, 1920, "h264", "aac"):
        hold("MEDIA_FORMAT")
    url = BASE + "?lang=" + language + "&campaign=" + campaign
    if v["survey_url"] != url or not v.get("description") or not v.get("title"):
        hold("COPY_OR_URL")
    if language == "ja":
        lead = "琉球大学の学生と企業・経営者をつなぐ交流事業を検討しています。企業PRや体験イベント、意見交換などへのニーズを調査しています。アンケートへのご協力をお願いします。"
    else:
        lead = "We are exploring ways to connect businesses with university students in Japan through promotional activities, experiential events and the exchange of ideas. Please help us by completing our market survey."
    caption = lead + "\n\n" + v["description"] + "\n" + url
    if len(caption) > 2000:
        hold("CAPTION_LENGTH")
    return p, v, caption


def check_intake(language, campaign):
    url = BASE + "?lang=" + language + "&campaign=" + campaign
    r = requests.get(url, timeout=20, headers={"User-Agent": "survey-video-build/1.0"}, allow_redirects=False)
    if r.status_code != 200:
        hold("PUBLIC_HTTP_" + str(r.status_code))
    match = re.search(r'<script[^>]+id=["\']survey-config["\'][^>]*>(.*?)</script>', r.text[:256000], re.I | re.S)
    if not match:
        hold("PUBLIC_CONFIG_MISSING")
    cfg = json.loads(html.unescape(match.group(1)))
    if not (cfg.get("enabled") is True and cfg.get("environment") == "production" and str(cfg.get("retentionDays")) == "365" and cfg.get("privacyUrl") == PRIVACY and cfg.get("turnstileSiteKey")):
        hold("INTAKE_NOT_VERIFIED_OPEN")
    return True


def post_body(platform, account_id, caption, url, tiktok):
    target = {"platform": platform, "accountId": account_id}
    if platform == "instagram":
        target["platformSpecificData"] = {"isAiGenerated": True}
    elif platform == "tiktok":
        if not tiktok:
            hold("TIKTOK_OPTIONS_NOT_APPROVED")
    else:
        hold("PLATFORM")
    body = {"content": caption, "mediaItems": [{"type": "video", "url": url}], "platforms": [target], "publishNow": True}
    if platform == "tiktok":
        body["tiktokSettings"] = tiktok
    return body


def tiktok_options(client, account_id, seconds, approved):
    info = client._get(f"/accounts/{account_id}/tiktok/creator-info", params={"mediaType": "video"})
    if info.get("creator", {}).get("canPostMore") is not True or int(info.get("postingLimits", {}).get("maxVideoDurationSec", 0)) < math.ceil(seconds):
        hold("TIKTOK_CAPACITY")
    levels = info.get("privacyLevels", [])
    if "PUBLIC_TO_EVERYONE" not in levels:
        hold("TIKTOK_PUBLIC_NOT_ALLOWED")
    if not approved:
        hold("TIKTOK_OPTIONS_NOT_APPROVED")
    return {"privacy_level": "PUBLIC_TO_EVERYONE", "allow_comment": True, "allow_duet": False, "allow_stitch": False, "content_preview_confirmed": True, "express_consent_given": True, "video_made_with_ai": True, "commercialContentType": "brand_organic"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--language", choices=LANES, required=True)
    p.add_argument("--media", type=Path, required=True)
    p.add_argument("--publish", action="store_true")
    p.add_argument("--tiktok-approved", action="store_true")
    p.add_argument("--platform", choices=["instagram", "tiktok", "all"], default="all")
    args = p.parse_args()
    market, campaigns = LANES[args.language]
    cfg = json.loads((ROOT / "config/social_lanes.json").read_text(encoding="utf-8"))
    if cfg.get("base_url") != "https://zernio.com/api/v1":
        hold("BASE_URL")
    lane = cfg["languages"][args.language]
    if lane.get("market") != market:
        hold("MARKET")
    media = {c: read_media(args.media, c, args.language) for c in campaigns}
    ledger = GitHubSocialPostLedger.from_environment()
    if ledger.branch != BRANCH or ledger.repository != "shihuiarenjinba-png/youtube-auto":
        hold("LEDGER_BRANCH")
    if args.publish and (os.environ.get("SURVEY_RELEASE_VERIFIED") != "true" or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"):
        hold("RELEASE_GATE")
    errors = 0
    for platform in ("instagram", "tiktok"):
        if args.platform not in ("all", platform):
            continue
        for i, row in enumerate(lane[platform]):
            account_id = row["account_id"]
            record_key = ""
            reserved = started = False
            try:
                account = resolve_advertising_account(cfg, language=args.language, platform=platform, account_id=account_id)
                client = ActionsZernioClient(cfg["base_url"], os.environ.get(account["credential_env"], ""))
                health = client.account_health(account_id)
                if not (health.get("account_id") == account_id and health.get("platform", "").lower() == platform and health.get("can_post") is True and health.get("token_valid") is True and not health.get("needs_reconnect") and health.get("status") == "healthy"):
                    hold("ACCOUNT_HEALTH")
                order = campaigns[i % 2:] + campaigns[:i % 2]
                state, _ = ledger._read()
                chosen = None
                for campaign in order:
                    path, v, caption = media[campaign]
                    ident = idempotency_key(campaign_id=campaign, source_hash=digest(args.media / "quality-report.json"), video_hash=v["sha256"], platform=platform, account_id=account_id)
                    key = hashlib.sha256(ident.encode()).hexdigest()
                    now = datetime.now(timezone.utc)
                    policy = ledger_policy_state(state, campaign_id=campaign, video_sha256=v["sha256"], platform=platform, account_id=account_id, idempotency_key_sha256=key, now=now)
                    if policy["duplicate_found"]:
                        continue
                    if policy["posts_today"] >= 1 or (policy["last_posted_at"] and (now-policy["last_posted_at"]).total_seconds() < 86400):
                        hold("DAILY_CAP")
                    if any(r.get("platform")==platform and r.get("account_id")==account_id and r.get("status") in {"RESERVED","MEDIA_UPLOADED","SUBMISSION_UNKNOWN","CREATED"} for r in state["records"]):
                        hold("UNRESOLVED_PRIOR_SUBMISSION")
                    chosen = (campaign, path, v, caption, ident, key, now)
                    break
                if chosen is None:
                    print(json.dumps({"platform": platform, "account_id": account_id, "status": "NO_NEW_MEDIA"}))
                    continue
                campaign, path, v, caption, ident, record_key, now = chosen
                if not args.publish:
                    capacity = client.tiktok_capacity(account_id) if platform == "tiktok" else None
                    print(json.dumps({"market": market, "platform": platform, "account_id": account_id, "campaign": campaign, "sha256": v["sha256"], "capacity": capacity, "status": "PLAN_ONLY", "post_performed": False}))
                    continue
                check_intake(args.language, campaign)
                check_intake(args.language, "direct")
                tiktok = tiktok_options(client, account_id, v["duration_seconds"], args.tiktok_approved) if platform == "tiktok" else None
                campaign_data = {"status": "ACTIVE", "grounding_status": "PASS", "official_url": BASE, "cta_url": v["survey_url"], "source_urls": [v["survey_url"]], "market": market}
                account["purpose"] = "advertising"
                ledger.reserve_post(record={"idempotency_key_sha256": record_key, "campaign_id": campaign, "market": market, "language": args.language, "platform": platform, "account_id": account_id, "source_hash": digest(args.media / "quality-report.json"), "video_sha256": v["sha256"], "media_upload_performed": False, "social_post_created": False}, campaign=campaign_data, account=account, platform=platform, capacity_ok=True, now=now)
                reserved = True
                uploaded = client.upload_temp_media(path)
                url = uploaded["public_url"]
                host = urlparse(url).hostname or ""
                if urlparse(url).scheme != "https" or not (host == "zernio.com" or host.endswith(".zernio.com")):
                    hold("MEDIA_HOST")
                ledger.update_post(record_key, status="MEDIA_UPLOADED", media_upload_performed=True, media_uploaded_at=datetime.now(timezone.utc).isoformat())
                check_intake(args.language, campaign)
                started = True
                response = client._post_json("/posts", body=post_body(platform, account_id, caption, url, tiktok), extra_headers={"Idempotency-Key": ident})
                post = _extract_post(response)
                pid = str(post.get("_id") or post.get("id") or post.get("postId") or "")
                if not pid:
                    hold("POST_ID_MISSING")
                ledger.update_post(record_key, status="CREATED", social_post_created=True, zernio_post_id=pid, post_status="submitted")
                try:
                    result = build_reconciliation_result(client.get_post(pid), platform=platform, account_id=account_id, zernio_post_id=pid)
                except Exception:
                    print(json.dumps({"platform":platform,"account_id":account_id,"status":"CREATED_RECONCILE_REQUIRED","post_id":pid}))
                    continue
                if not result["public_url_confirmed"]:
                    print(json.dumps({"platform":platform,"account_id":account_id,"status":"CREATED_URL_PENDING","post_id":pid}))
                    continue
                ledger.update_post(record_key, status="PUBLISHED", platform_post_id=result["platform_post_id"], post_status="published", published_url=result["published_url"], published_url_verified=True, published_at=result["published_at"])
                print(json.dumps({"platform":platform,"account_id":account_id,"status":"PUBLISHED","url":result["published_url"]}))
            except Exception as exc:
                errors += 1
                if reserved:
                    try:
                        ledger.update_post(record_key, status="SUBMISSION_UNKNOWN" if started else "ABORTED_BEFORE_POST", failure_code="SURVEY_POST_ERROR")
                    except Exception:
                        pass
                code = str(exc) if str(exc).startswith("HOLD_") and len(str(exc)) < 150 else type(exc).__name__
                print(json.dumps({"platform":platform,"account_id":account_id,"status":code,"external_post_may_have_started":started}))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

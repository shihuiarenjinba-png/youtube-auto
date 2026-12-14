"""JP survey YouTube: read-only preflight, explicit guarded publication, reconciliation."""
import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.run_survey_social import read_media, check_intake, BRANCH, hold
from core.social_post_ledger import GitHubSocialPostLedger, ledger_policy_state

CHANNEL = "UC4n0nR7IBwN1KKr9T32RP_w"
REPO = "shihuiarenjinba-png/youtube-auto"
UPLOAD_SCOPES = {"https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube", "https://www.googleapis.com/auth/youtube.force-ssl", "https://www.googleapis.com/auth/youtubepartner"}
CAMPAIGNS = ("jp-female", "jp-male")
HASHES = {
    "jp-female": "3f0a3d8938b502c15b76997c1bcde02aa4bbb9ce6120fc84444d15f60daf7deb",
    "jp-male": "f8c8576c564d2b69f69d0295cd930803e161c06c767977a521da2e574ab26441",
}

def api():
    response = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["CLIENT_ID"], "client_secret": os.environ["CLIENT_SECRET"],
        "refresh_token": os.environ["REFRESH_TOKEN"], "grant_type": "refresh_token"
    }, timeout=20)
    if response.status_code != 200:
        hold("OAUTH_REFRESH")
    token = response.json()
    if not set(str(token.get("scope") or "").split()) & UPLOAD_SCOPES:
        hold("UPLOAD_SCOPE")
    service = build("youtube", "v3", credentials=Credentials(token=token["access_token"]), cache_discovery=False)
    channels = service.channels().list(part="snippet,contentDetails",mine=True,maxResults=2).execute(num_retries=0).get("items",[])
    if len(channels)!=1 or channels[0]["id"]!=CHANNEL:
        hold("CHANNEL_IDENTITY")
    return service, channels[0]["contentDetails"]["relatedPlaylists"]["uploads"]

def scan(service, playlist):
    result, page = [], None
    for _ in range(20):
        args = dict(part="snippet",playlistId=playlist,maxResults=50)
        if page:
            args["pageToken"] = page
        data = service.playlistItems().list(**args).execute(num_retries=0)
        result += data.get("items",[])
        page = data.get("nextPageToken")
        if not page:
            return result
    hold("UPLOAD_SCAN_INCOMPLETE")

def metadata(v):
    title = v["title"] if v["campaign"]=="jp-female" else "学生と企業の意見交換に関するアンケート｜琉球大学の学生との交流ニーズ調査"
    description = v["description"]
    if v["survey_url"] not in description:
        description += "\n\n" + v["survey_url"]
    description += "\n\n本動画はAIによる合成音声・映像を使用しています。大学公認・公式提携の事業ではありません。アンケートは動画内QRコードからもアクセスできます。"
    if not title or len(title)>100 or len(description.encode("utf-8"))>5000 or any(c in title+description for c in ("<",">")):
        hold("YOUTUBE_METADATA")
    return {"snippet":{"title":title,"description":description,"categoryId":"22","defaultLanguage":"ja"},"status":{"privacyStatus":"public","selfDeclaredMadeForKids":False,"containsSyntheticMedia":True}}

def identify(service, vid):
    items = service.videos().list(part="snippet,status,processingDetails",id=vid).execute(num_retries=0).get("items",[])
    if len(items)!=1 or items[0]["snippet"]["channelId"]!=CHANNEL:
        hold("VIDEO_IDENTITY")
    item=items[0]
    status=item["status"]
    processing=item.get("processingDetails",{}).get("processingStatus")
    public = status.get("privacyStatus")=="public" and status.get("uploadStatus")=="processed"
    return {"video_id":vid,"privacy":status.get("privacyStatus"),"upload_status":status.get("uploadStatus"),"processing":processing,"public_api_confirmed":public,"url":"https://www.youtube.com/watch?v="+vid}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--media",type=Path,required=True)
    parser.add_argument("--campaign",choices=CAMPAIGNS,default="jp-female")
    parser.add_argument("--mode",choices=["plan","publish","reconcile"],default="plan")
    args=parser.parse_args()
    if os.environ.get("GITHUB_REPOSITORY")!=REPO or os.environ.get("GITHUB_REF_NAME")!=BRANCH:
        hold("REPOSITORY_BRANCH")
    service, playlist=api()
    rows=scan(service,playlist)
    ledger=GitHubSocialPostLedger.from_environment()
    state, sha=ledger._read()
    records=[r for r in state["records"] if r.get("platform")=="youtube" and r.get("account_id")==CHANNEL]
    if args.mode=="reconcile":
        for record in records:
            vid=record.get("platform_post_id")
            if vid:
                result = identify(service,vid)
                if result["public_api_confirmed"] and record["status"] in {"CREATED","SUBMISSION_UNKNOWN"}:
                    if os.environ.get("GITHUB_EVENT_NAME")!="workflow_dispatch":
                        hold("RECONCILIATION_GATE")
                    ledger.update_post(record["idempotency_key_sha256"],status="PUBLISHED",published_url=result["url"],published_url_verified=False,post_status="public_api_confirmed",published_at=datetime.now(timezone.utc).isoformat())
                print(json.dumps(result))
            else:
                print(json.dumps({"status":record["status"],"reconciliation":"MANUAL_ID_REQUIRED"}))
        return
    path,v,_=read_media(args.media,args.campaign,"ja")
    if v["sha256"]!=HASHES[args.campaign]:
        hold("PINNED_MEDIA_HASH")
    body=metadata(v)
    duplicates=[r for r in rows if r.get("snippet",{}).get("title")==body["snippet"]["title"] or v["survey_url"] in r.get("snippet",{}).get("description","")]
    key=hashlib.sha256(("survey-youtube:"+CHANNEL+":"+v["sha256"]).encode()).hexdigest()
    now=datetime.now(timezone.utc)
    policy=ledger_policy_state(state,campaign_id=args.campaign,video_sha256=v["sha256"],platform="youtube",account_id=CHANNEL,idempotency_key_sha256=key,now=now)
    blockers=[]
    if duplicates or policy["duplicate_found"] or any(r.get("idempotency_key_sha256")==key for r in records):
        blockers.append("DUPLICATE")
    if any(r["status"] in {"RESERVED","CREATED","SUBMISSION_UNKNOWN","MEDIA_UPLOADED"} for r in records):
        blockers.append("UNRESOLVED_PRIOR_SUBMISSION")
    if policy["last_posted_at"] and (now-policy["last_posted_at"]).total_seconds()<86400:
        blockers.append("DAILY_CAP")
    try:
        check_intake("ja",args.campaign)
        check_intake("ja","direct")
    except Exception as exc:
        blockers.append(str(exc) if str(exc).startswith("HOLD_") else "INTAKE_CHECK_FAILED")
    if os.environ.get("SURVEY_RELEASE_VERIFIED")!="true":
        blockers.append("RELEASE_EVIDENCE")
    print(json.dumps({"mode":args.mode,"channel":CHANNEL,"campaign":args.campaign,"media_sha256":v["sha256"],"title":body["snippet"]["title"],"ai_disclosure":True,"uploads_scanned":len(rows),"blockers":blockers,"write_performed":False},ensure_ascii=False))
    if args.mode=="plan":
        return
    if blockers or os.environ.get("GITHUB_EVENT_NAME")!="workflow_dispatch":
        hold("PUBLICATION_GATE")
    # CAS reservation, prior to external write. Never retry uncertain writes.
    record={"idempotency_key_sha256":key,"campaign_id":args.campaign,"market":"JP","language":"ja","platform":"youtube","account_id":CHANNEL,"video_sha256":v["sha256"],"status":"RESERVED","reserved_at":now.isoformat(),"updated_at":now.isoformat()}
    state["records"].append(record)
    ledger._write(state,sha,"Reserve survey YouTube upload [social-ledger]")
    try:
        check_intake("ja",args.campaign)
        check_intake("ja","direct")
    except Exception:
        ledger.update_post(key,status="ABORTED_BEFORE_POST",failure_code="INTAKE_RECHECK")
        raise
    try:
        response=service.videos().insert(part="snippet,status",body=body,media_body=MediaFileUpload(str(path),mimetype="video/mp4",resumable=False)).execute(num_retries=0)
        vid=response.get("id","")
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid):
            hold("UPLOAD_ID_UNKNOWN")
        ledger.update_post(key,status="CREATED",platform_post_id=vid,post_status="submitted",social_post_created=True,media_upload_performed=True)
    except Exception:
        ledger.update_post(key,status="SUBMISSION_UNKNOWN",failure_code="YOUTUBE_UPLOAD_UNCERTAIN")
        raise
    result=identify(service,vid)
    if result["public_api_confirmed"]:
        ledger.update_post(key,status="PUBLISHED",published_url=result["url"],published_url_verified=False,post_status="public_api_confirmed",published_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps(result))

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"status":str(exc) if str(exc).startswith("HOLD_") and len(str(exc))<140 else type(exc).__name__}))
        raise SystemExit(2) from None

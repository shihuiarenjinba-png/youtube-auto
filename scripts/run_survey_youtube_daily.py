"""Isolated JP/US survey YouTube daily runner. No credential values or private
analytics in logs or the public repository. Reuse V2.1 and the existing durable
advertising ledger; ambiguous writes are never retried.
"""
import argparse, base64, hashlib, html, json, os, re, sys, time, unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError

ROOT=Path(__file__).resolve().parents[1]
REPO="shihuiarenjinba-png/youtube-auto"
LEDGER_BRANCH="codex/survey-jp-social-preflight-20261214"
LEDGER_PATH="data/social_post_ledger.json"
BASE="https://question-for-market-production.lingering-salad-74bc.workers.dev/"
PRIVACY="https://namidata-lab-public.lingering-salad-74bc.workers.dev/legal/disclosure-request"
HASHES={
    "jp-female":"3f0a3d8938b502c15b76997c1bcde02aa4bbb9ce6120fc84444d15f60daf7deb",
    "jp-male":"f8c8576c564d2b69f69d0295cd930803e161c06c767977a521da2e574ab26441",
    "en-female":"5c7130f8627b4588cd5dc510834ddc545b0a42d304983db2f7d58558de02d56d",
    "en-male":"4430322d7273ca054388b4112171755f3e89a752fda5127787d9e43ef181ff51"
}
JP_CHANNEL="UC4n0nR7IBwN1KKr9T32RP_w"
DENY={"UCCuMoJvZvdeUTdLaZR5tzPw","UCeyLvckqiM7eYMgKOAh_OkA"}
UPLOAD_SCOPES={"https://www.googleapis.com/auth/"+s for s in ("youtube.upload","youtube","youtube.force-ssl","youtubepartner")}
UNCERTAIN={"RESERVED","CREATED","SUBMISSION_UNKNOWN","MEDIA_UPLOADED"}
ACTIVE=UNCERTAIN|{"PUBLISHED","FAILED"}
RUN_ID=os.environ.get("GITHUB_RUN_ID","local-test")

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




def contact_check():
    # A successful HTTP response alone is not evidence of a suitable survey
    # contact. Known purchase-only form is explicitly held; owner review is
    # still required even if this heuristic does not identify a mismatch.
    try:
        r=requests.get(PRIVACY,timeout=20,allow_redirects=False)
        if r.status_code!=200:
            return "CONTACT_HTTP_"+str(r.status_code)
        if purchase_only(r.text[:500000]):
            return "CONTACT_PURCHASE_ONLY"
        return None
    except requests.RequestException:
        return "CONTACT_UNREACHABLE"

def purchase_only(content):
    t=html.unescape(content).lower()
    return any(s in t for s in ("precontract","considering a purchase","購入を検討","購入前の情報開示","pre-contract"))

def write_allowed(ref,event,mode):
    return ref=="main" and event in {"schedule","workflow_dispatch"} and mode=="publish"

def emit(**data):
    if "public_counts" in data:
        with open("survey-youtube-metrics-"+os.environ.get("SURVEY_MARKET","local")+".jsonl","a",encoding="utf-8") as f:
            f.write(json.dumps(data,ensure_ascii=False,sort_keys=True)+"\n")
        data=dict(data);data.pop("public_counts",None)
    print(json.dumps(data,ensure_ascii=False,sort_keys=True),flush=True)
    # Persist only bounded diagnostic fields, never raw exceptions or credentials.
    diagnostic = diagnostic_record(data)
    if diagnostic:
        market = os.environ.get("SURVEY_MARKET", "local")
        if market not in {"jp", "us", "local"}: market = "local"
        with open("survey-youtube-diagnostics-"+market+".jsonl","a",encoding="utf-8") as f:
            f.write(json.dumps(diagnostic,sort_keys=True)+"\n")

def diagnostic_record(data):
    allowed = {"market","status","contact_check","blockers","candidate_errors","skipped","missing_secret_names","oauth_error","oauth_http","mode","write_performed"}
    result = {}
    for key in allowed & data.keys():
        value = data[key]
        values = value if isinstance(value,list) else [value]
        if all(isinstance(v,(bool,int)) or (isinstance(v,str) and re.fullmatch(r"[A-Za-z0-9_]{1,100}",v)) for v in values):
            result[key] = value
    # Only fixed internal recovery codes are persisted, not arbitrary API text.
    if result.get("status") == "RECONCILE_FAILED":
        reason = data.get("reason")
        if isinstance(reason, str) and reason in {
            "HOLD_VIDEO_ID", "HOLD_VIDEO_IDENTITY", "HOLD_VIDEO_ASSET_IDENTITY",
            "HOLD_LEDGER_READ", "HOLD_LEDGER_SCHEMA", "HOLD_LEDGER_TRANSITION",
            "HOLD_LEDGER_WRITE", "HOLD_LEDGER_WRITE_UNCERTAIN", "HOLD_LEDGER_CONFLICT",
            "Timeout", "ConnectionError", "KeyError", "ValueError", "TypeError"
        }:
            result["reason"] = reason
        else:
            result["reason"] = "OTHER_RECONCILE_ERROR"
    return result if any(k in result for k in ("status","contact_check","blockers","missing_secret_names","oauth_error")) else {}


def now():
    return datetime.now(timezone.utc)

def safe_error(exc):
    if isinstance(exc,HttpError):
        reason="unknown"
        try:
            v=json.loads(exc.content)["error"]["errors"][0]["reason"]
            if isinstance(v,str) and re.fullmatch(r"[A-Za-z0-9_]{1,64}",v):
                reason=v
        except Exception:
            pass
        return "HTTP_"+str(exc.resp.status)+"_"+reason
    s=str(exc)
    return s if re.fullmatch(r"HOLD_[A-Z0-9_]{1,100}",s) else type(exc).__name__

def lane(market):
    config=json.loads((ROOT/"config/account_namespaces.json").read_text())
    entry=config["advertising"][market]
    lang="ja" if market=="jp" else "en"
    if entry["language"]!=lang or entry["market"]!=market.upper() or config["advertising"]["fallback_policy"]!="DENY":
        hold("NAMESPACE")
    expected=entry.get("expected_channel_id") or ""
    if expected in DENY or (market=="jp" and expected!=JP_CHANNEL) or (market=="us" and expected==JP_CHANNEL):
        hold("CHANNEL_CONFIG")
    return expected,lang

def api(market,expected):
    keys=["CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN"]
    names=["AD_YOUTUBE_"+k+"_"+market.upper() for k in keys]
    missing=[n for n in names if not os.environ.get(n,"").strip()]
    if missing:
        emit(market=market,missing_secret_names=missing,expected_channel_configured=bool(expected))
        hold("OAUTH_SECRETS_MISSING")
    data={k.lower():os.environ[n] for k,n in zip(keys,names)}
    data["grant_type"]="refresh_token"
    r=requests.post("https://oauth2.googleapis.com/token",data=data,timeout=20)
    if r.status_code!=200:
        try:
            e=r.json().get("error","unknown")
        except Exception:
            e="unknown"
        if e not in {"invalid_grant","invalid_client","unauthorized_client","invalid_request","access_denied"}: e="unknown"
        emit(market=market,oauth_http=r.status_code,oauth_error=e)
        hold("OAUTH_REFRESH")
    token=r.json()
    scopes=set(str(token.get("scope") or "").split())
    if not scopes & UPLOAD_SCOPES:
        hold("UPLOAD_SCOPE")
    service=build("youtube","v3",credentials=Credentials(token=token["access_token"]),cache_discovery=False)
    rows=service.channels().list(part="snippet,contentDetails",mine=True,maxResults=2).execute(num_retries=0).get("items",[])
    if len(rows)!=1:
        hold("CHANNEL_IDENTITY")
    actual=rows[0]["id"]
    if actual in DENY or (market=="us" and actual==JP_CHANNEL):
        hold("WRONG_CHANNEL")
    if not expected:
        emit(market=market,candidate_channel_id=actual,expected_channel_configured=False,write_performed=False)
        hold("US_CHANNEL_ID_NOT_CONFIRMED")
    if actual!=expected:
        hold("CHANNEL_IDENTITY")
    emit(market=market,channel_id=actual,oauth_refresh=True,upload_scope=True,read_access=True,analytics_scope="https://www.googleapis.com/auth/yt-analytics.readonly" in scopes,expires_in=token.get("expires_in"),oauth_production_confirmed=os.environ.get("SURVEY_YOUTUBE_OAUTH_PRODUCTION_"+market.upper())=="true")
    return service,rows[0]["contentDetails"]["relatedPlaylists"]["uploads"]

def inventory(service,playlist,channel):
    result=[]
    seen_ids=set()
    page=None
    for _ in range(20):
        args=dict(part="contentDetails",playlistId=playlist,maxResults=50)
        if page: args["pageToken"]=page
        data=service.playlistItems().list(**args).execute(num_retries=0)
        ids=[x["contentDetails"]["videoId"] for x in data.get("items",[])]
        if seen_ids.intersection(ids):
            hold("INVENTORY_INCOMPLETE")
        seen_ids.update(ids)
        if ids:
            items=service.videos().list(part="snippet,status",id=",".join(ids)).execute(num_retries=0).get("items",[])
            if len(items)!=len(ids) or len(set(ids))!=len(ids) or {x.get("id") for x in items}!=set(ids) or any(x["snippet"]["channelId"]!=channel for x in items):
                hold("INVENTORY_INCOMPLETE")
            result.extend(items)
        page=data.get("nextPageToken")
        if not page: return result
    hold("INVENTORY_INCOMPLETE")

def stamp(s):
    try:
        parsed = datetime.fromisoformat(s.replace("Z","+00:00"))
        return parsed if parsed.utcoffset() is not None else None
    except (AttributeError,ValueError,TypeError): return None

def key_for(channel,sha):
    # Same identity formula as the legacy Japanese uploader.
    return hashlib.sha256(("survey-youtube:"+channel+":"+sha).encode()).hexdigest()

def marker(key):
    return "Survey asset ID: "+key

def media(folder,campaign,lang):
    path,v,_=read_media(folder,campaign,lang)
    if v["sha256"]!=HASHES.get(campaign):
        hold("PINNED_MEDIA_HASH")
    title=v["title"]
    if campaign=="jp-male":
        title="学生と企業の意見交換に関するアンケート｜琉球大学の学生との交流ニーズ調査"
    if campaign=="en-male":
        title="Student and business exchange in Japan | Market survey"
    desc=v["description"]
    if v["survey_url"] not in desc: desc+="\n\n"+v["survey_url"]
    if lang=="ja":
        desc+="\n\n本動画はAIによる合成音声・映像を使用しています。大学公認・公式提携の事業ではありません。アンケートは動画内QRコードからもアクセスできます。"
        if campaign=="jp-male" and ("Pocket TTS" not in desc or "creativecommons.org/licenses/by/4.0" not in desc):
            hold("VOICE_ATTRIBUTION")
    else:
        desc+="\n\nThis video uses AI-generated audio and visuals. This is an independent initiative, not officially endorsed by or affiliated with a university. Scan the QR code in the video to access the survey."
    return path,v,title,desc

def body_for(title,desc,lang,key):
    desc+="\n\n"+marker(key)
    if not title or len(title)>100 or len(desc.encode("utf-8"))>5000 or any(c in title+desc for c in "<>"):
        hold("METADATA")
    return {"snippet":{"title":title,"description":desc,"categoryId":"22","defaultLanguage":lang},"status":{"privacyStatus":"public","selfDeclaredMadeForKids":False,"containsSyntheticMedia":True}}

def gh(method,payload=None):
    token=os.environ.get("SOCIAL_LEDGER_TOKEN","")
    if not token: hold("LEDGER_TOKEN")
    url="https://api.github.com/repos/"+REPO+"/contents/"+LEDGER_PATH
    headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28"}
    return requests.request(method,url,headers=headers,params={"ref":LEDGER_BRANCH} if method=="GET" else None,json=payload,timeout=30)

def read_ledger():
    r=gh("GET")
    if r.status_code!=200: hold("LEDGER_READ")
    data=r.json()
    state=json.loads(base64.b64decode(data["content"]))
    if state.get("schema_version")!=1 or not isinstance(state.get("records"),list): hold("LEDGER_SCHEMA")
    return state,data["sha"]

def mutate(fn):
    # CAS retries only for explicit 409 conflicts; never repeat a video upload.
    for _ in range(4):
        state,sha=read_ledger()
        fn(state["records"])
        content=base64.b64encode((json.dumps(state,ensure_ascii=False,indent=2)+"\n").encode()).decode()
        try:
            r=gh("PUT",{"message":"Update survey YouTube ledger [social-ledger]","branch":LEDGER_BRANCH,"sha":sha,"content":content})
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            # Never retry an ambiguous PUT. Confirm the entire intended state.
            try:
                observed,_=read_ledger()
            except Exception:
                hold("LEDGER_WRITE_UNCERTAIN")
            if observed==state: return
            hold("LEDGER_WRITE_UNCERTAIN")
        if r.status_code==200: return
        if 500 <= r.status_code <= 599:
            # Server errors can arrive after the write was committed.
            try:
                observed,_=read_ledger()
            except Exception:
                hold("LEDGER_WRITE_UNCERTAIN")
            if observed==state: return
            hold("LEDGER_WRITE_UNCERTAIN")
        if r.status_code!=409: hold("LEDGER_WRITE")
        time.sleep(2)
    hold("LEDGER_CONFLICT")

def channel_records(records,channel):
    return [r for r in records if r.get("platform")=="youtube" and r.get("account_id")==channel]

def policy(records,channel,sha,key,at):
    rows=channel_records(records,channel)
    if any(r.get("status") not in ACTIVE|{"ABORTED_BEFORE_POST"} for r in rows):
        hold("LEDGER_STATUS_UNKNOWN")
    if any(r.get("status") in UNCERTAIN for r in rows): return "UNRESOLVED_PRIOR_SUBMISSION"
    if any(r.get("status") in ACTIVE and (r.get("idempotency_key_sha256")==key or r.get("video_sha256")==sha) for r in rows): return "DUPLICATE"
    for r in rows:
        if r.get("status") in ACTIVE:
            d=stamp(r.get("published_at")) or stamp(r.get("reserved_at")) or stamp(r.get("updated_at"))
            if not d or at-d<timedelta(days=1): return "DAILY_CAP"
    return None

def reserve(record):
    def change(rows):
        reason=policy(rows,record["account_id"],record["video_sha256"],record["idempotency_key_sha256"],now())
        if reason: hold(reason)
        matches=[i for i,r in enumerate(rows) if r.get("idempotency_key_sha256")==record["idempotency_key_sha256"]]
        if len(matches)>1: hold("LEDGER_DUPLICATE_KEY")
        if matches: rows[matches[0]]=record
        else: rows.append(record)
    mutate(change)

def update(key,channel,expected,**data):
    def change(rows):
        matches=[r for r in channel_records(rows,channel) if r.get("idempotency_key_sha256")==key]
        if len(matches)!=1 or matches[0].get("status") not in expected: hold("LEDGER_TRANSITION")
        matches[0].update(data,updated_at=now().isoformat(),last_reconciled_at=now().isoformat(),last_run_id=RUN_ID)
    mutate(change)

def identify(service,channel,vid,key):
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid): hold("VIDEO_ID")
    items=service.videos().list(part="snippet,status,processingDetails,statistics",id=vid).execute(num_retries=0).get("items",[])
    if len(items)!=1 or items[0].get("id")!=vid or items[0]["snippet"]["channelId"]!=channel: hold("VIDEO_IDENTITY")
    x=items[0]
    if marker(key) not in x["snippet"].get("description","").splitlines(): hold("VIDEO_ASSET_IDENTITY")
    s=x["status"]; p=x.get("processingDetails",{}).get("processingStatus")
    url="https://www.youtube.com/watch?v="+vid
    ready=s.get("privacyStatus")=="public" and s.get("uploadStatus")=="processed" and p=="succeeded"
    public_url=False
    if ready:
        try:
            rr=requests.get("https://www.youtube.com/oembed",params={"url":url,"format":"json"},timeout=20)
            public_url=rr.status_code==200 and rr.json().get("title")==x["snippet"]["title"]
        except Exception: pass
    result={"video_id":vid,"privacy":s.get("privacyStatus"),"upload_status":s.get("uploadStatus"),"processing":p,"public_url_verified":public_url,"url":url}
    if ready and public_url:
        result["published_at"]=x["snippet"].get("publishedAt")
        result["public_counts"]={k:int(v) for k,v in x.get("statistics",{}).items() if k in {"viewCount","likeCount","commentCount"}}
        result["metrics_at"]=now().isoformat()
    return result

def reconcile(service,channel,records,items,write):
    for r in channel_records(records,channel):
        if r.get("status") not in UNCERTAIN|{"PUBLISHED"}: continue
        key=r["idempotency_key_sha256"]
        vid=r.get("platform_post_id")
        if not vid:
            matches=[x["id"] for x in items if marker(key) in x["snippet"].get("description","").splitlines()]
            if len(matches)!=1:
                emit(status="HOLD_UNCERTAIN_ID",market=r.get("market"),campaign=r.get("campaign_id"));continue
            vid=matches[0]
        try:
            result=identify(service,channel,vid,key)
            emit(channel_id=channel,campaign=r.get("campaign_id"),**result)
            if write and result["public_url_verified"]:
                update(key,channel,UNCERTAIN|{"PUBLISHED"},status="PUBLISHED",platform_post_id=vid,published_url=result["url"],published_url_verified=True,published_at=result.get("published_at") or r.get("published_at") or now().isoformat(),post_status="public_api_and_oembed_confirmed",api_result={k:result[k] for k in ("privacy","upload_status","processing")})
            elif write and not r.get("platform_post_id") and r.get("status") in UNCERTAIN:
                update(key,channel,UNCERTAIN,status="CREATED",platform_post_id=vid,post_status="recovered_pending_verification")
            elif write and r.get("status")=="PUBLISHED":
                # Preserve history but never claim a new public verification.
                update(key,channel,{"PUBLISHED"},published_url_verified=False,post_status="public_recheck_failed")
        except Exception as exc:
            emit(status="RECONCILE_FAILED",reason=safe_error(exc),campaign=r.get("campaign_id"))

def selection_outcome(selected, errors, skipped, blockers, write):
    if errors:
        return "HOLD_MEDIA_OR_INTAKE"
    if not selected:
        return "NO_NEW_CANDIDATE" if skipped and all(x in {"DUPLICATE","NATIVE_DUPLICATE"} for x in skipped) else "HOLD_NO_CANDIDATE"
    if blockers:
        return "HOLD_RELEASE"
    return "READY" if write else "PLAN_READY"

def run(args):
    market=args.market
    if os.environ.get("GITHUB_REPOSITORY")!=REPO: hold("REPOSITORY")
    event=os.environ.get("GITHUB_EVENT_NAME")
    ref=os.environ.get("GITHUB_REF_NAME")
    write=write_allowed(ref,event,args.mode)
    expected,lang=lane(market)
    contact_blocker=contact_check()
    emit(market=market,contact_check=contact_blocker or "HTTP_OK_OWNER_REVIEW_REQUIRED")
    prefix="jp" if market=="jp" else "en"
    candidates=[]
    candidate_errors=[]
    for campaign in (prefix+"-female",prefix+"-male"):
        try:
            path,v,title,desc=media(args.media,campaign,lang)
            check_intake(lang,campaign)
            check_intake(lang,"direct")
            emit(market=market,campaign=campaign,media_sha256=v["sha256"],intake="OPEN",media="VERIFIED")
            candidates.append((campaign,path,v,title,desc))
        except Exception as exc:
            candidate_errors.append(safe_error(exc))
            emit(market=market,campaign=campaign,status=safe_error(exc))
    service,playlist=api(market,expected)
    items=inventory(service,playlist,expected)
    state,_=read_ledger()
    reconcile(service,expected,state["records"],items,write)
    state,_=read_ledger()
    blockers=[contact_blocker] if contact_blocker else []
    if os.environ.get("SURVEY_RELEASE_VERIFIED")!="true": blockers.append("RELEASE_EVIDENCE")
    if os.environ.get("SURVEY_YOUTUBE_AUTO_ENABLED_"+market.upper())!="true": blockers.append("MARKET_ENABLE")
    if os.environ.get("SURVEY_YOUTUBE_OAUTH_PRODUCTION_"+market.upper())!="true": blockers.append("OAUTH_PRODUCTION_EVIDENCE")
    # QR and exact per-asset intake checked above; channel-profile link confirmation
    # is intentionally a separate owner-verified requirement.
    if os.environ.get("SURVEY_YOUTUBE_PROFILE_LINK_VERIFIED_"+market.upper())!="true": blockers.append("PROFILE_LINK_EVIDENCE")
    selected=None
    skipped=[]
    recent=any(not stamp(x["snippet"].get("publishedAt")) or now()-stamp(x["snippet"].get("publishedAt"))<timedelta(days=1) for x in items)
    if recent: blockers.append("CHANNEL_DAILY_CAP")
    for campaign,path,v,title,desc in candidates:
        k=key_for(expected,v["sha256"])
        reason=policy(state["records"],expected,v["sha256"],k,now())
        if not reason and any(marker(k) in x["snippet"].get("description","") or v["survey_url"] in x["snippet"].get("description","") or x["snippet"].get("title")==title for x in items):
            reason="NATIVE_DUPLICATE"
        if reason:
            skipped.append(reason)
            emit(market=market,campaign=campaign,status=reason)
            continue
        if selected is None: selected=(campaign,path,v,title,desc,k)
    emit(market=market,channel_id=expected,uploads_scanned=len(items),mode=args.mode,blockers=blockers,selected=selected[0] if selected else None,write_performed=False)
    outcome=selection_outcome(selected, candidate_errors, skipped, blockers, write)
    if outcome != "READY":
        emit(market=market,status=outcome,candidate_errors=candidate_errors,skipped=skipped,blockers=blockers)
        return
    campaign,path,v,title,desc,k=selected
    body=body_for(title,desc,lang,k)
    record={"idempotency_key_sha256":k,"campaign_id":campaign,"market":market.upper(),"language":lang,"platform":"youtube","account_id":expected,"video_sha256":v["sha256"],"status":"RESERVED","reserved_at":now().isoformat(),"updated_at":now().isoformat(),"run_id":RUN_ID}
    reserve(record)
    try:
        check_intake(lang,campaign);check_intake(lang,"direct")
        reason=contact_check()
        if reason: hold(reason)
    except Exception:
        update(k,expected,{"RESERVED"},status="ABORTED_BEFORE_POST",failure_code="INTAKE_RECHECK")
        raise
    try:
        # No retry of an uncertain insert. Reserve first, then retain the returned ID.
        request=service.videos().insert(part="snippet,status",body=body,media_body=MediaFileUpload(str(path),mimetype="video/mp4",resumable=True,chunksize=8*1024*1024))
        response=None
        while response is None:
            _,response=request.next_chunk(num_retries=0)
        vid=response.get("id","")
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid): hold("UPLOAD_ID_UNKNOWN")
    except Exception as exc:
        update(k,expected,{"RESERVED"},status="SUBMISSION_UNKNOWN",failure_code=safe_error(exc))
        raise
    update(k,expected,{"RESERVED"},status="CREATED",platform_post_id=vid,post_status="submitted",social_post_created=True,media_upload_performed=True)
    emit(market=market,campaign=campaign,video_id=vid,status="CREATED")
    for _ in range(12):
        result=identify(service,expected,vid,k)
        if result["public_url_verified"]:
            update(k,expected,{"CREATED"},status="PUBLISHED",published_url=result["url"],published_url_verified=True,published_at=result.get("published_at") or now().isoformat(),post_status="public_api_and_oembed_confirmed",api_result={i:result[i] for i in ("privacy","upload_status","processing")})
            emit(market=market,campaign=campaign,status="PUBLISHED",**result)
            return
        if result["processing"] in {"failed","terminated"} or result["upload_status"] in {"failed","rejected","deleted"}: break
        time.sleep(15)
    emit(market=market,campaign=campaign,status="CREATED_RECONCILE_REQUIRED",**result)

class Tests(unittest.TestCase):
    def test_ambiguous_ledger_write(self):
        from unittest.mock import patch
        for error in (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            for outcome in ("match","mismatch","unreadable"):
                before={"schema_version":1,"records":[]}
                intended={"schema_version":1,"records":[{"status":"RESERVED"}]}
                observed=(intended,"new") if outcome=="match" else ({"schema_version":1,"records":[]},"old")
                if outcome=="unreadable": observed=RuntimeError("read failed")
                with self.subTest(error=error.__name__,outcome=outcome), patch(__name__+".read_ledger",side_effect=[(before,"old"),observed]) as read, patch(__name__+".gh",side_effect=error("lost response")) as put:
                    change=lambda rows: rows.append({"status":"RESERVED"})
                    if outcome=="match":
                        mutate(change)
                    else:
                        with self.assertRaisesRegex(RuntimeError,"HOLD_LEDGER_WRITE_UNCERTAIN"):
                            mutate(change)
                    self.assertEqual(put.call_count,1)
                    self.assertEqual(read.call_count,2)

    def test_server_error_ledger_write(self):
        from unittest.mock import Mock, patch
        for status in (500, 502, 503, 504):
            for outcome in ("match", "mismatch", "unreadable"):
                before={"schema_version":1,"records":[]}
                intended={"schema_version":1,"records":[{"status":"RESERVED"}]}
                observed=(intended,"new") if outcome=="match" else ({"schema_version":1,"records":[]},"old")
                if outcome=="unreadable": observed=RuntimeError("read failed")
                with self.subTest(status=status,outcome=outcome), patch(__name__+".read_ledger",side_effect=[(before,"old"),observed]) as read, patch(__name__+".gh",return_value=Mock(status_code=status)) as put:
                    change=lambda rows: rows.append({"status":"RESERVED"})
                    if outcome=="match":
                        mutate(change)
                    else:
                        with self.assertRaisesRegex(RuntimeError,"HOLD_LEDGER_WRITE_UNCERTAIN"):
                            mutate(change)
                    self.assertEqual(put.call_count,1)
                    self.assertEqual(read.call_count,2)

    def test_recovery_identity(self):
        from unittest.mock import Mock, patch
        service=Mock()
        service.videos.return_value.list.return_value.execute.return_value={"items":[{"id":"abcdefghijk","snippet":{"channelId":"a","description":"wrong"},"status":{}}]}
        with self.assertRaisesRegex(RuntimeError,"HOLD_VIDEO_ASSET_IDENTITY"):
            identify(service,"a","abcdefghijk","k")
        service.videos.return_value.list.return_value.execute.return_value["items"][0]["snippet"]["description"]=marker("k")
        row={"platform":"youtube","account_id":"a","status":"RESERVED","idempotency_key_sha256":"k"}
        items=[{"id":"abcdefghijk","snippet":{"description":marker("k")}}]
        with patch(__name__+".update") as save, patch(__name__+".emit"):
            reconcile(service,"a",[row],items,False)
            save.assert_not_called()
            reconcile(service,"a",[row],items,True)
            save.assert_called_once_with("k","a",UNCERTAIN,status="CREATED",platform_post_id="abcdefghijk",post_status="recovered_pending_verification")
        self.assertEqual(policy([row],"a","x","k",now()),"UNRESOLVED_PRIOR_SUBMISSION")

    def test_reconcile_exact_marker(self):
        from unittest.mock import patch, Mock
        row={"platform":"youtube","account_id":"a","status":"RESERVED","idempotency_key_sha256":"k"}
        items=[{"id":"abcdefghijk","snippet":{"description":marker("k")+"suffix"}},
               {"id":"zzzzzzzzzzz","snippet":{"description":marker("k")}}]
        with patch(__name__+".identify",return_value={"public_url_verified":False}) as identify_mock, patch(__name__+".emit"), patch(__name__+".update") as save:
            reconcile(Mock(),"a",[row],items,False)
            self.assertEqual(identify_mock.call_args.args[2],"zzzzzzzzzzz")
            save.assert_not_called()

    def test_response_video_id_mismatch(self):
        from unittest.mock import Mock
        service=Mock()
        service.videos.return_value.list.return_value.execute.return_value={"items":[{"id":"zzzzzzzzzzz","snippet":{"channelId":"a","description":marker("k")},"status":{}}]}
        with self.assertRaisesRegex(RuntimeError,"HOLD_VIDEO_IDENTITY"):
            identify(service,"a","abcdefghijk","k")
        service.playlistItems.return_value.list.return_value.execute.return_value={"items":[{"contentDetails":{"videoId":"abcdefghijk"}}]}
        with self.assertRaisesRegex(RuntimeError,"HOLD_INVENTORY_INCOMPLETE"):
            inventory(service,"playlist","a")

    def test_inventory_cross_page(self):
        from unittest.mock import Mock
        for second in ("abcdefghijk", "zzzzzzzzzzz"):
            with self.subTest(second=second):
                service=Mock()
                first="abcdefghijk"
                service.playlistItems.return_value.list.return_value.execute.side_effect=[
                    {"items":[{"contentDetails":{"videoId":first}}],"nextPageToken":"next"},
                    {"items":[{"contentDetails":{"videoId":second}}]}]
                service.videos.return_value.list.return_value.execute.side_effect=[
                    {"items":[{"id":first,"snippet":{"channelId":"a"}}]},
                    {"items":[{"id":second,"snippet":{"channelId":"a"}}]}]
                if second==first:
                    with self.assertRaisesRegex(RuntimeError,"HOLD_INVENTORY_INCOMPLETE"):
                        inventory(service,"playlist","a")
                    self.assertEqual(service.videos.return_value.list.call_count,1)
                else:
                    self.assertEqual([x["id"] for x in inventory(service,"playlist","a")],[first,second])

    def test_diagnostic_record(self):
        self.assertEqual(diagnostic_record({'market':'us','status':'HOLD_OAUTH_SECRETS_MISSING','access_token':'secret','public_counts':{'viewCount':1}}), {'market':'us','status':'HOLD_OAUTH_SECRETS_MISSING'})
        self.assertEqual(diagnostic_record({'status':'unsafe raw error / token'}), {})
        self.assertEqual(diagnostic_record({'blockers':['RELEASE_EVIDENCE']}), {'blockers':['RELEASE_EVIDENCE']})

    def test_reconcile_diagnostic_reason(self):
        self.assertEqual(diagnostic_record({"status":"RECONCILE_FAILED","reason":"HOLD_VIDEO_IDENTITY"}), {"status":"RECONCILE_FAILED","reason":"HOLD_VIDEO_IDENTITY"})
        for reason in ("secretToken123", "raw error / token", None, ["HOLD_VIDEO_ID"]):
            self.assertEqual(diagnostic_record({"status":"RECONCILE_FAILED","reason":reason}), {"status":"RECONCILE_FAILED","reason":"OTHER_RECONCILE_ERROR"})
        self.assertEqual(diagnostic_record({"status":"READY","reason":"HOLD_VIDEO_ID"}), {"status":"READY"})

    def test_selection_outcome(self):
        self.assertEqual(selection_outcome(None, ["HOLD_MEDIA_HASH"], [], [], True), "HOLD_MEDIA_OR_INTAKE")
        self.assertEqual(selection_outcome(None, [], ["DUPLICATE", "NATIVE_DUPLICATE"], [], True), "NO_NEW_CANDIDATE")
        self.assertEqual(selection_outcome(None, [], ["UNRESOLVED_PRIOR_SUBMISSION"], [], True), "HOLD_NO_CANDIDATE")
        self.assertEqual(selection_outcome(True, [], [], ["RELEASE_EVIDENCE"], True), "HOLD_RELEASE")
        self.assertEqual(selection_outcome(True, [], [], [], False), "PLAN_READY")
        self.assertEqual(selection_outcome(True, [], [], [], True), "READY")

    def test_native_duplicate_preserves_prior_hold(self):
        from unittest.mock import patch, Mock
        from contextlib import ExitStack
        from types import SimpleNamespace
        channel="test-channel"
        asset={"sha256":"x","survey_url":"https://example.invalid/survey"}
        item={"snippet":{"description":asset["survey_url"],"title":"title","publishedAt":(now()-timedelta(days=2)).isoformat()}}
        row={"platform":"youtube","account_id":channel,"status":"RESERVED"}
        for rows, native, expected in (
            ([row], [item], "HOLD_NO_CANDIDATE"),
            ([], [item], "NO_NEW_CANDIDATE"),
            ([], [], "PLAN_READY"),
        ):
            with self.subTest(expected=expected), ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"GITHUB_REPOSITORY":REPO,"GITHUB_REF_NAME":"main","GITHUB_EVENT_NAME":"workflow_dispatch","SURVEY_RELEASE_VERIFIED":"true","SURVEY_YOUTUBE_AUTO_ENABLED_JP":"true","SURVEY_YOUTUBE_OAUTH_PRODUCTION_JP":"true","SURVEY_YOUTUBE_PROFILE_LINK_VERIFIED_JP":"true"}))
                for name, value in {"lane":(channel,"ja"),"contact_check":None,"media":(Path("unused"),asset,"title","desc"),"check_intake":None,"api":(Mock(),"playlist"),"inventory":native,"read_ledger":({"records":rows},"sha"),"reconcile":None}.items():
                    stack.enter_context(patch(__name__+"."+name,return_value=value))
                emit_mock=stack.enter_context(patch(__name__+".emit"))
                reserve_mock=stack.enter_context(patch(__name__+".reserve"))
                run(SimpleNamespace(market="jp",mode="plan",media=Path("unused")))
                self.assertEqual(emit_mock.call_args.kwargs["status"],expected)
                reserve_mock.assert_not_called()

    def test_key_scope(self):
        self.assertNotEqual(key_for("a","x"),key_for("b","x"))
    def test_duplicate_and_cap(self):
        t=now(); k=key_for("a","x"); r={"platform":"youtube","account_id":"a","status":"PUBLISHED","video_sha256":"x","idempotency_key_sha256":k,"published_at":t.isoformat()}
        self.assertEqual(policy([r],"a","x",k,t),"DUPLICATE")
        self.assertEqual(policy([r],"a","y","new",t),"DAILY_CAP")
        self.assertIsNone(policy([r],"b","x",k,t))
        self.assertIsNone(policy([r],"a","y","new",t+timedelta(days=2)))
    def test_naive_timestamp_fails_closed(self):
        self.assertIsNone(stamp("2026-12-16T09:17:00"))
        self.assertIsNone(stamp("2026-12-16"))
        self.assertIsNotNone(stamp("2026-12-16T09:17:00+09:00"))
        r={"platform":"youtube","account_id":"a","status":"PUBLISHED","published_at":"2026-12-16T09:17:00"}
        self.assertEqual(policy([r],"a","y","new",now()),"DAILY_CAP")

    def test_uncertain(self):
        r={"platform":"youtube","account_id":"a","status":"RESERVED"}
        self.assertEqual(policy([r],"a","x","k",now()),"UNRESOLVED_PRIOR_SUBMISSION")
    def test_metadata(self):
        b=body_for("title","description","en","k")
        self.assertTrue(b["status"]["containsSyntheticMedia"])
        self.assertEqual(b["status"]["privacyStatus"],"public")
        self.assertIn(marker("k"),b["snippet"]["description"])
        with self.assertRaises(RuntimeError): body_for("<bad>","d","ja","k")
    def test_contact_purchase_only(self):
        self.assertTrue(purchase_only("Use this form if you are considering a purchase"))
        self.assertTrue(purchase_only('name="preContract"'))
        self.assertFalse(purchase_only("General survey questions"))
    def test_write_gate(self):
        self.assertFalse(write_allowed("main","push","publish"))
        self.assertFalse(write_allowed("codex/test","workflow_dispatch","publish"))
        self.assertFalse(write_allowed("main","workflow_dispatch","plan"))
        self.assertTrue(write_allowed("main","schedule","publish"))
        self.assertTrue(write_allowed("main","workflow_dispatch","publish"))
    def test_namespace(self):
        self.assertEqual(lane("jp"),(JP_CHANNEL,"ja"))
        self.assertNotIn(lane("us")[0],DENY|{JP_CHANNEL})

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--market",choices=["jp","us"])
    p.add_argument("--mode",choices=["plan","publish"],default="plan")
    p.add_argument("--media",type=Path,default=Path("survey-media"))
    p.add_argument("--self-test",action="store_true")
    args=p.parse_args()
    if args.self_test:
        unittest.main(argv=[sys.argv[0]])
    if not args.market: p.error("--market is required")
    try:
        run(args)
    except Exception as exc:
        emit(market=args.market,status=safe_error(exc))
        raise SystemExit(2) from None

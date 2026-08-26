#!/usr/bin/env python3
"""Local AI Video Studio control plane.
Stdlib-only HTTP server for the companion web UI. No secrets are returned.
"""
from __future__ import annotations
import json, os, re, shutil, subprocess, sys, threading, time, hashlib, uuid, urllib.parse, urllib.request, xml.etree.ElementTree as ET, calendar
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from asset_manifest import reconcile, record_rejection, event as manifest_event

ROOT = Path(__file__).resolve().parent
CP_SERIES = {}
try:
    import importlib.util
    _cp_spec=importlib.util.spec_from_file_location("cp_pipeline_series",ROOT/"Guided Experiences"/"consciousness_protocol.py")
    _cp_mod=importlib.util.module_from_spec(_cp_spec); _cp_spec.loader.exec_module(_cp_mod)
    CP_SERIES=_cp_mod.SERIES
except Exception:
    CP_SERIES={}
HOST, PORT = "127.0.0.1", 8773
MAX_LOG = 400
LORE_TASK_RANGES = {"metadata":(0,1),"story-bible":(0,1),"hero-paragraphs":(0,2),"paragraphs":(0,3),"sentences":(0,4),"shot-list":(0,5),"scene-board":(0,5),"tts":(5,25),"images":(25,50),"image-regeneration":(25,50),"parallax":(50,75),"music":(75,76),"video-pass-1":(76,87),"video-pass-2":(87,98),"render":(76,98),"final-chapters":(98,99),"upload":(99,99.5),"discord-announcement":(99.5,100)}
CP_TASK_RANGES={"framework":(1,8),"manuscript":(8,35),"tts":(35,55),"whisper":(55,60),"music":(60,70),"terminal":(70,78),"render":(78,97),"final-chapters":(97,99),"verify":(98,99),"upload":(99,100)}
CRAYON_TASK_RANGES = {"rounds":(1,55),"final-production":(55,95),"final-chapters":(95,99)}
CRAYON_TASKS = {"rounds":"Debate rounds","final-production":"Final production","final-chapters":"Final video chapter markers"}
SPLIT_TASK_RANGES = {"metadata":(0,5),"story-bible":(5,12),"paragraphs":(12,25),"shot-list":(25,38),"scene-board":(38,45),"tts":(45,58),"images":(58,72),"parallax":(72,82),"music":(82,87),"render":(87,94),"final-chapters":(94,97),"upload":(97,99),"discord-announcement":(99,100)}
SHORTS_TASK_RANGES = {"source":(1,10),"script":(10,25),"images":(25,50),"tts":(25,55),"render":(55,94),"final-chapters":(94,97),"upload":(97,100)}
WORKFLOWS = {}
LOCK = threading.RLock()
_SAVE_LOCK = threading.Lock()
PROCS = {}
WORKFLOW_PATH = ROOT / "control_workflows.json"
try:
    from shared_rss import RSS_FEEDS as SHARED_RSS_FEEDS
except Exception:
    SHARED_RSS_FEEDS=[]
RSS_DEFAULTS = list(SHARED_RSS_FEEDS) or ["https://feeds.bbci.co.uk/news/world/rss.xml", "https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml"]
try:
    CP_THEME_OPTIONS = list(json.loads((ROOT / "Guided Experiences" / "terminal_themes.json").read_text(encoding="utf-8")).keys())
except Exception:
    CP_THEME_OPTIONS = ["green"]
SETUP_SCHEMAS = {
    "documentary-style": {"label":"Documentary Style","questions":[
        {"id":"topic","label":"Topic / angle (or leave blank for idea generation)","type":"text","default":"","required":False},
        {"id":"video_length","label":"Video length (minutes)","type":"number","default":25,"required":True},
        {"id":"source_mode","label":"Source mode","type":"select","default":"rss","options":["rss","manual","url","fictional"]},
        {"id":"source_value","label":"Manual topic, URL, or selected idea","type":"textarea","default":"","required":False},
        {"id":"idea_count","label":"Ideas to generate","type":"number","default":10},
        {"id":"resolution","label":"Resolution","type":"select","default":"1440p","options":["1080p","1440p","4k"]},
        {"id":"style","label":"Visual style","type":"select","default":"arcane","options":["arcane","bold-outline","noir","synthwave"]},
        {"id":"image_backend","label":"Image backend","type":"select","default":"codex","options":["codex","local","fal","runpod"]},
        {"id":"video_backend","label":"Video backend","type":"select","default":"local","options":["local","fal","runpod"]},
        {"id":"render_shorts","label":"Render Shorts after full video","type":"select","default":"yes","options":["yes","no"]},
        {"id":"short_count","label":"Number of Shorts","type":"number","default":3}
    ]},
    "documentary-style-shorts": {"label":"Short Documentary Clips","questions":[
        {"id":"source_mode","label":"Source mode","type":"select","default":"rss","options":["rss","manual","url","fictional"]},
        {"id":"source_value","label":"Manual topic, URL, or selected idea","type":"textarea","default":"","required":False},
        {"id":"idea_count","label":"Ideas to generate","type":"number","default":10},
        {"id":"duration","label":"Duration (seconds)","type":"number","default":60},
        {"id":"image_backend","label":"Image backend","type":"select","default":"higgsfield","options":["higgsfield","codex","local"]},
        {"id":"video_backend","label":"Motion backend","type":"select","default":"higgsfield","options":["higgsfield","none"]}
    ]},
    "crayon-diet": {"label":"Debate Show","questions":[
        {"id":"upload_to_youtube","label":"Upload to YouTube?","type":"select","default":"yes","options":["yes","no"]},
        {"id":"mode","label":"Debate mode","type":"select","default":"debate","options":["debate","podcast","council"]},
        {"id":"rounds","label":"Debate rounds","type":"number","default":12},
        {"id":"source_mode","label":"Source mode","type":"select","default":"rss","options":["rss","manual","url","fictional"]},
        {"id":"source_value","label":"Manual topic, URL, or selected idea","type":"textarea","default":"","required":False},
        {"id":"idea_count","label":"Ideas to generate","type":"number","default":10},
        {"id":"audience","label":"Audience","type":"text","default":"curious adults"},
        {"id":"render_shorts","label":"Render Shorts","type":"select","default":"no","options":["yes","no"]}
    ]},
    "crayon-lore": {"label":"Lore Stories", "questions":[
        {"id":"episode_num","label":"Episode number","type":"number","default":1,"required":True},
        {"id":"resolution","label":"Output resolution (affects image upscale + final video)","type":"select","default":"1440p","options":["1440p","1080p","4k"]},
        {"id":"thumbnail_backend","label":"Thumbnail image-gen provider","type":"select","default":"codex","options":["codex","fal","runpod","local"]},
        {"id":"thumbnail_model","label":"Thumbnail model","type":"select","default":"gpt-image-2","options":["gpt-image-2"]},
        {"id":"image_backend","label":"Episode image-gen provider","type":"select","default":"codex","options":["codex","fal","runpod","local"]},
        {"id":"image_model","label":"Episode image model","type":"select","default":"gpt-image-2","options":["gpt-image-2"]},
        {"id":"regen_shots","label":"Regenerate all shot images?","type":"select","default":"no","options":["no","yes"]},
        {"id":"regen_chapters","label":"Regenerate all chapter-card images?","type":"select","default":"no","options":["no","yes"]},
        {"id":"style","label":"Style profile","type":"text","default":"arcane"},
        {"id":"story_source","label":"Story source","type":"select","default":"file","options":["paste","file","url"]},
        {"id":"story_value","label":"Lore text, .md/.txt path, or URL","type":"textarea","default":"","required":True},
        {"id":"rewrite_lore","label":"Re-write this using LLM?","type":"select","default":"no","options":["yes","no"]},
        {"id":"easter_egg","label":"Hide an easter egg in one shot?","type":"select","default":"yes","options":["yes","no"]},
                {"id":"easter_egg_name","label":"Easter egg","type":"select","default":"duck pope","options":["duck pope"]},
                {"id":"easter_egg_prompt","label":"Easter egg name + prompt (Edit)","type":"textarea","default":"duck pope: In the far background, very small and soft-focus, is the Duck Pope - an ancient majestic sacred tiny white duck dressed as a pope, wearing a tall two-peaked white-and-gold papal mitre and a small white papal robe with gold trim. He is tiny and barely noticeable in the distance, blurred, not the subject of the shot, a subtle hidden detail."},
    ]},
    "consciousness-protocol": {"label":"Guided Experiences","questions":[
        {"id":"upload_to_youtube","label":"Upload to YouTube?","type":"select","default":"yes","options":["yes","no"]},
        {"id":"video_length","label":"Video length (minutes)","type":"number","default":120,"required":True},
        {"id":"idea_count","label":"Ideas to generate","type":"number","default":10},
        {"id":"terminal_theme","label":"Terminal visual theme","type":"select","default":"green","options":CP_THEME_OPTIONS}
    ]}
}

# Shared upload scheduling controls shown in every pipeline setup modal.
STYLE_OPTIONS=["arcane","bold-outline","noir","synthwave"]
for _schema in SETUP_SCHEMAS.values():
    _ids={q["id"] for q in _schema["questions"]}
    if "style" not in _ids:
        _schema["questions"].insert(0,{"id":"style","label":"Visual style (uses the selected style-sheet images)","type":"select","default":"arcane","options":STYLE_OPTIONS})
for _schema in SETUP_SCHEMAS.values():
    _ids={q["id"] for q in _schema["questions"]}
    if "upload_to_youtube" not in _ids:
        _schema["questions"].append({"id":"run_mode","label":"Run mode","type":"select","default":"production","options":["production","sandbox"]})
    else:
        for _q in _schema["questions"]:
            if _q.get("id")=="upload_to_youtube":
                _q.update({"id":"run_mode","label":"Run mode","default":"production","options":["production","sandbox"]})
    _schema["questions"].extend([
        {"id":"schedule_upload","label":"Schedule upload?","type":"select","default":"no","options":["no","yes"]},
        {"id":"schedule_datetime","label":"Melbourne upload date and time","type":"datetime-local","default":""},
    ])

def preview_story_paragraphs(values):
    """Return source paragraphs for the web preview without rewriting them."""
    raw = str((values or {}).get("story_value", "") or "").strip()
    if not raw:
        return []
    source = str((values or {}).get("story_source", "file") or "file").lower()
    if source == "file" or raw.lower().endswith((".md", ".txt")):
        try:
            raw = Path(raw).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return []
    if source == "url" or re.match(r"^https?://", raw, re.I):
        return []
    lines = raw.splitlines()
    if lines and re.match(r"^\s*\[Lore Stories #", lines[0], re.I):
        raw = "\n".join(lines[1:])
    return [re.sub(r"\s+", " ", block).strip()
            for block in re.split(r"\n\s*\n", raw)
            if block.strip()]

def pipeline_next_episode(pipe):
    cfg=PIPELINES.get(pipe,{})
    counter=cfg.get("root",ROOT)/".episode_counter"
    highest=0
    try: highest=int(counter.read_text(encoding="utf-8").strip() or "0")
    except (OSError,ValueError): pass
    # Existing episode folders are authoritative if they are ahead of the counter.
    root=cfg.get("root",ROOT)/"episodes"
    if root.exists():
        for p in root.glob("ep*"):
            m=re.fullmatch(r"ep(\d+)",p.name,re.I)
            if m: highest=max(highest,int(m.group(1)))
    return highest+1

def setup_schema_for(pipe, schema):
    out=dict(schema)
    out["questions"]=[dict(q) for q in schema.get("questions",[])]
    for q in out["questions"]:
        if q.get("id")=="episode_num":
            q["default"]=pipeline_next_episode(pipe)
    return out

def workflow_state(wid):
    with LOCK:
        return WORKFLOWS.get(wid)

def save_workflows():
    """Persist workflow state atomically so capture threads cannot truncate it."""
    payload=json.dumps(WORKFLOWS, indent=2, ensure_ascii=False)
    with _SAVE_LOCK:
        tmp=WORKFLOW_PATH.with_name(WORKFLOW_PATH.name + ".tmp")
        try:
            tmp.write_text(payload, encoding="utf-8")
            if WORKFLOW_PATH.exists():
                try:
                    WORKFLOW_PATH.with_suffix(".bak").write_text(
                        WORKFLOW_PATH.read_text(encoding="utf-8"), encoding="utf-8")
                except OSError:
                    pass
            os.replace(tmp, WORKFLOW_PATH)
        except OSError:
            try: tmp.unlink(missing_ok=True)
            except OSError: pass

def load_workflows():
    global WORKFLOWS
    for candidate in (WORKFLOW_PATH, WORKFLOW_PATH.with_suffix(".bak")):
        try:
            data=json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(data,dict):
                WORKFLOWS=data
                if candidate != WORKFLOW_PATH:
                    print("[CONTROL] restored workflows from backup",flush=True)
                return
        except Exception: continue
    WORKFLOWS={}

load_workflows()
AUTH_STATE_PATH = ROOT / "youtube_auth_status.json"
AUTH_STALE_SECONDS = 3600
MELBOURNE = ZoneInfo("Australia/Melbourne")
SCHEDULE_PATH = ROOT / "scheduled_jobs.json"

def scheduled_jobs():
    return load_json(SCHEDULE_PATH, [])

def save_scheduled_jobs(items):
    # Atomic durable schedule write. Keep a backup so a reboot/power loss cannot
    # destroy the only copy of a pending upload.
    payload=json.dumps(items, indent=2, ensure_ascii=False)
    tmp=SCHEDULE_PATH.with_suffix('.tmp'); tmp.write_text(payload,encoding='utf-8')
    if SCHEDULE_PATH.exists():
        try: SCHEDULE_PATH.with_suffix('.bak').write_text(SCHEDULE_PATH.read_text(encoding='utf-8'),encoding='utf-8')
        except OSError: pass
    os.replace(tmp,SCHEDULE_PATH)

def pid_alive(pid):
    """Check a Windows PID without trusting os.kill(pid, 0) alone."""
    if not pid:
        return False
    try:
        pid=int(pid)
    except (TypeError, ValueError):
        return False
    if os.name == "nt":
        try:
            r=subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, timeout=10)
            return r.returncode == 0 and bool(re.search(rf"\b{pid}\b", r.stdout))
        except Exception:
            return False
    try:
        os.kill(pid,0)
        return True
    except OSError:
        return False

def scheduled_upload_marker(job):
    vals=job.get("values") or {}; pipe=safe_id(job.get("pipeline","")); cfg=PIPELINES.get(pipe) or {}
    raw_ep=vals.get("episode_num") or vals.get("episode")
    try: ep=int(raw_ep) if raw_ep not in (None, "") else 0
    except (TypeError,ValueError): ep=0
    roots=[Path(cfg.get("root")) if cfg.get("root") else ROOT, Path(cfg.get("script",ROOT)).parent]
    for base in roots:
        if ep:
            for p in (base/"episodes"/f"ep{ep:03d}"/"video"/"upload.json",
                      base/"episodes"/f"ep{ep:03d}"/"upload.json"):
                if p.is_file(): return str(p)
    return ""

def reconcile_scheduled_jobs():
    jobs=scheduled_jobs(); changed=False; now_dt=datetime.now(timezone.utc)
    for job in jobs:
        state=job.get('state','scheduled')
        if state=='running':
            pid=int(job.get('pid') or 0)
            alive=pid_alive(pid)
            if not alive:
                marker=scheduled_upload_marker(job)
                if marker:
                    job.update({'state':'complete','completed_at':now(),'upload_marker':marker,'last_error':''})
                else:
                    job['state']='scheduled'; job['recovered_at']=now(); job['last_error']='Scheduled process ended before upload marker; retrying'; job['attempt_count']=int(job.get('attempt_count',0))+1
                changed=True
        if job.get('state')=='scheduled' and job.get('utc_datetime'):
            try:
                if datetime.fromisoformat(str(job['utc_datetime']).replace('Z','+00:00'))<=now_dt and not job.get('overdue'):
                    job['overdue']=True; changed=True
            except Exception: pass
    if changed: save_scheduled_jobs(jobs)
    return jobs

def local_schedule(job):
    value = str(job.get("local_datetime", "")).strip()
    try:
        dt = datetime.fromisoformat(value).replace(tzinfo=MELBOURNE)
        return {**job, "local_datetime": dt.isoformat(timespec="minutes"), "utc_datetime": dt.astimezone(timezone.utc).isoformat()}
    except ValueError:
        raise ValueError("local_datetime must be YYYY-MM-DDTHH:MM in Australia/Melbourne")

def pipeline_for_root(p):
    rp = p.resolve()
    candidates = [(cfg["root"].resolve(), name) for name, cfg in PIPELINES.items() if cfg.get("root")]
    matches = [(len(str(root)), name) for root, name in candidates if root == rp or root in rp.parents]
    return max(matches)[1] if matches else None

def auth_states():
    try:return json.loads(AUTH_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:return {}

def save_auth_states(states):
    tmp=AUTH_STATE_PATH.with_suffix('.tmp'); tmp.write_text(json.dumps(states,indent=2),encoding='utf-8'); tmp.replace(AUTH_STATE_PATH)

def auth_state(channel):
    return auth_states().get(channel,{"status":"unknown"})

def update_auth_state(channel,result):
    states=auth_states(); ok=bool(result.get('ok')); states[channel]={"status":"connected" if ok else "failed","channel_name":result.get('channel_name',''),"checked_at":now(),"error":result.get('status','') if not ok else ""}; save_auth_states(states); return states[channel]

CHANNELS = {
    "documentary-style": {"label":"Documentary Style", "pipelines":["documentary-style","documentary-style-shorts"]},
    "crayon-diet": {"label":"Debate Show", "pipelines":["crayon-diet","crayon-lore"]},
    "consciousness-protocol": {"label":"Guided Experiences", "pipelines":["consciousness-protocol"]},
}
PIPELINES = {
    "documentary-style": {"label":"Documentary Style", "accent":"#ef4444", "script":ROOT/"system_breakers.py", "channel":"documentary-style"},
    "documentary-style-shorts": {"label":"Short Documentary Clips", "accent":"#991b1b", "script":ROOT/"Shorts"/"split_node_shorts.py", "channel":"documentary-style"},
    "crayon-diet": {"label":"Debate Show", "accent":"#facc15", "script":ROOT/"Debate Show"/"crayon_diet.py", "channel":"crayon-diet"},
    "crayon-lore": {"label":"Lore Stories", "accent":"#22c55e", "script":ROOT/"Lore Stories"/"crayon_lore.py", "channel":"crayon-diet"},
    "consciousness-protocol": {"label":"Guided Experiences", "accent":"#8b5cf6", "script":ROOT/"Guided Experiences"/"consciousness_protocol.py", "channel":"consciousness-protocol"},
}
PIPELINES["documentary-style"]["root"] = ROOT / "Documentary Style"
PIPELINES["documentary-style-shorts"]["root"] = ROOT / "Shorts"
PIPELINES["crayon-diet"]["root"] = ROOT / "Debate Show"
PIPELINES["crayon-lore"]["root"] = ROOT / "Lore Stories"
PIPELINES["consciousness-protocol"]["root"] = ROOT / "Guided Experiences"

def auth_module():
    import importlib.util
    spec=importlib.util.spec_from_file_location("youtube_reauth_control",ROOT/"youtube_reauth.py"); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod

def auth_call(channel, action, code=None):
    mod=auth_module()
    if action=="url": return {"ok":True,"channel":channel,"auth_url":mod.build_auth_url(channel)}
    if action=="exchange": return mod.exchange_code(channel,code or "")
    if action=="stats": return auth_module().channel_stats(channel)
    return mod.verify_channel(channel) if action=="verify" else mod.channel_status(channel)

def playlist_call(channel):
    return auth_module().list_playlists(channel)

def now(): return datetime.now(timezone.utc).isoformat()

def pipeline_python():
    """Use the same Python environment as the control plane unless overridden."""
    return os.environ.get("SYSTEM_BREAKERS_PYTHON") or sys.executable

def _workflow_is_resume(w):
    vals=w.get("values") or {}
    return bool(w.get("resume_episode") or vals.get("resume_disk_state")
                or vals.get("resume_from_task") or vals.get("resume_workflow_id"))

def _video_candidates(pipe, values):
    cfg=PIPELINES.get(pipe) or {}
    roots=[]
    for p in (cfg.get("root"), cfg.get("script", ROOT).parent, ROOT):
        if p and Path(p).is_dir() and Path(p) not in roots:
            roots.append(Path(p))
    raw_ep=values.get("episode_num") or values.get("episode")
    try: ep=int(raw_ep) if raw_ep not in (None, "") else 0
    except (TypeError,ValueError): ep=0
    seen=set()
    exact=[]; recent=[]
    for base in roots:
        if ep:
            exact += [
                base/"episodes"/f"ep{ep:03d}"/"video"/f"ep{ep:03d}.mp4",
                base/"episodes"/f"ep{ep:03d}"/"video"/f"ep{ep}.mp4",
            ]
            for folder in (base/"rendered_video", base/"rendered"/"video"):
                if folder.is_dir(): exact += list(folder.glob(f"*ep{ep}_*.mp4"))
        for folder in (base/"episodes", base/"rendered_video", base/"rendered"/"video"):
            if not folder.is_dir(): continue
            try:
                for p in folder.rglob("*.mp4"):
                    if p in seen or "test" in {x.casefold() for x in p.parts}: continue
                    seen.add(p); recent.append(p)
            except OSError: continue
    return exact, recent

def workflow_artifact(w):
    """Return a real rendered MP4 for a workflow, if one exists and probes."""
    pipe=w.get("pipeline", ""); vals=w.get("values") or {}
    exact,recent=_video_candidates(pipe, vals)
    allow_existing=_workflow_is_resume(w)
    started=w.get("started_at") or w.get("created_at") or ""
    try:
        started_epoch=datetime.fromisoformat(started.replace("Z","+00:00")).timestamp()
    except Exception: started_epoch=0
    ordered=[]
    for p in exact + recent:
        if p not in ordered: ordered.append(p)
    for p in ordered:
        try:
            if not p.is_file() or p.stat().st_size < 1000: continue
            if p not in exact and not allow_existing and started_epoch and p.stat().st_mtime < started_epoch-5: continue
            r=subprocess.run(["ffprobe","-v","error","-show_entries","format=duration:stream=codec_type",
                             "-of","json",str(p)],
                            capture_output=True,text=True,timeout=20)
            if r.returncode==0:
                probe=json.loads(r.stdout or "{}")
                duration=float((probe.get("format") or {}).get("duration") or 0)
                kinds={s.get("codec_type") for s in (probe.get("streams") or [])}
                if duration>0.05 and {"video","audio"} <= kinds:
                    return str(p)
        except Exception: continue
    return ""

def workflow_episode_dir(w):
    """Resolve the episode folder that belongs to a live workflow."""
    artifact = Path(str(w.get("artifact_path", ""))) if w.get("artifact_path") else None
    if artifact and artifact.is_file():
        for parent in [artifact, *artifact.parents]:
            if re.fullmatch(r"ep\d+", parent.name, re.I) and parent.is_dir():
                return parent
    pipe = str(w.get("pipeline", "")); cfg = PIPELINES.get(pipe) or {}
    root = Path(cfg.get("root", ROOT)) / "episodes"
    vals = w.get("values") or {}
    raw = vals.get("episode_num") or vals.get("episode")
    if raw in (None, ""):
        for rec in reversed(w.get("logs") or []):
            m=re.search(r"Episode\s+#?(\d+)",str(rec.get("message", "")),re.I)
            if m:
                raw=m.group(1); break
    try:
        if raw not in (None, ""):
            exact = root / f"ep{int(raw):03d}"
            if exact.is_dir(): return exact
    except (TypeError, ValueError):
        pass
    if root.is_dir():
        eps = [p for p in root.glob("ep*") if p.is_dir()]
        if eps: return max(eps, key=lambda p: p.stat().st_mtime)
    return None

def workflow_preview_payload(w, task="", since=0):
    logs = list(w.get("logs") or [])
    try: since = max(0, int(since or 0))
    except (TypeError, ValueError): since = 0
    task = str(task or "")
    outputs = w.get("task_outputs") or {}
    text = outputs.get(task) or []
    if not isinstance(text, list): text = [text]
    if not text: text = [x.get("message", "") for x in logs]
    ep = workflow_episode_dir(w); assets = []
    if ep and ep.is_dir():
        try:
            for p in sorted(ep.rglob("*"), key=lambda x: str(x).lower()):
                if not p.is_file() or p.stat().st_size < 1000: continue
                rel = str(p.relative_to(ep)).replace("\\", "/")
                suffix = p.suffix.lower()
                kind = ("image" if suffix in {".png", ".jpg", ".jpeg", ".webp"}
                        else "video" if suffix in {".mp4", ".webm", ".mov"}
                        else "audio" if suffix in {".wav", ".mp3", ".m4a", ".ogg", ".flac"}
                        else "text")
                if kind != "text":
                    assets.append({"path": rel, "kind": kind, "size": p.stat().st_size,
                                   "url": "/api/asset?episode=" + urllib.parse.quote(ep.name) + "&path=" + urllib.parse.quote(rel)})
                if len(assets) >= 120: break
        except OSError: pass
    return {"workflow_id": w.get("id"), "pipeline": w.get("pipeline"), "task": task,
            "stage": w.get("stage"), "progress": w.get("progress", 0),
            "text": text[-MAX_LOG:], "logs": logs[since:], "next_since": len(logs),
            "assets": assets, "artifact_path": w.get("artifact_path", "")}

def _watch_reconnected_workflow(wid, pid):
    while pid_alive(pid):
        time.sleep(2)
    with LOCK:
        w=WORKFLOWS.get(wid)
        if not w or w.get("stage") not in ("running","paused","waiting","uploading"): return
        artifact=workflow_artifact(w)
        w["artifact_path"]=artifact
        w["stage"]="complete" if artifact else "failed"
        w["progress"]=100 if artifact else min(99,float(w.get("progress",1)))
        msg=("Reattached process finished; output artifact verified: " + artifact
             if artifact else "Reattached process ended without a valid rendered MP4.")
        w.setdefault("logs",[]).append({"time":now(),"message":msg})
        save_workflows()

def reconcile_workflows():
    """Repair persisted background state after a control-server restart."""
    changed=False
    for wid,w in list(WORKFLOWS.items()):
        if w.get("stage") not in ("running","paused","waiting","uploading"): continue
        pid=w.get("pid")
        if pid_alive(pid):
            was_attached=wid in PROCS or bool(w.get("reattached"))
            PROCS[wid]=int(pid)
            if not was_attached:
                w["reattached"]=True
                w.setdefault("logs",[]).append({"time":now(),"message":f"Reattached to live pipeline process (PID {pid})."})
                threading.Thread(target=_watch_reconnected_workflow,args=(wid,int(pid)),daemon=True).start()
                changed=True
        else:
            recovered=workflow_artifact(w)
            if recovered:
                w["stage"]="complete"; w["progress"]=100; w["artifact_path"]=recovered; w.setdefault("logs",[]).append({"time":now(),"message":"Recovered verified rendered artifact after control-server restart."}); w["error"]=""; changed=True; continue
            w["stage"]="failed"; w["progress"]=min(99,float(w.get("progress",1)))
            w.setdefault("logs",[]).append({"time":now(),"message":"Control server recovered a stale workflow: process is no longer alive."})
            w["error"]="process_not_alive_after_control_restart"; changed=True
    if changed: save_workflows()

def safe_id(v): return re.sub(r"[^a-zA-Z0-9_-]", "", str(v))
def human_size(n):
    for u in ("B","KB","MB","GB"):
        if n < 1024: return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"
def ep_dirs():
    # Each pipeline is isolated. Lore Stories is intentionally sourced only
    # from this exact directory, with no fallback to parent or other pipelines.
    roots=[
        ROOT,
        ROOT/"Documentary Style",
        ROOT/"Shorts",
        ROOT/"Debate Show",
        ROOT/"Lore Stories",
        ROOT/"Guided Experiences",
    ]
    found=[]
    for base in roots:
        episode_root=base/"episodes"
        if not episode_root.is_dir():
            continue
        for p in episode_root.iterdir():
            if p.is_dir() and re.fullmatch(r"ep\d+", p.name, re.I):
                found.append(p)
    return sorted(found, key=lambda p:(episode_pipeline(p), p.name.lower()))
def folder_stats(p):
    count=size=0
    if p.exists():
        for f in p.rglob("*"):
            if f.is_file():
                count+=1
                try:size+=f.stat().st_size
                except OSError: pass
    return count,size

def manifest_path(ep): return ep/"episode_manifest.json"
CHAPTER_START = "<!-- YOUTUBE_CHAPTERS_START -->"
CHAPTER_END = "<!-- YOUTUBE_CHAPTERS_END -->"

def episode_pipeline(ep):
    """Determine pipeline from the configured root, never from a substring guess."""
    return pipeline_for_root(ep) or "unknown"

def episode_channel(ep):
    pipe = episode_pipeline(ep)
    return PIPELINES.get(pipe, {}).get("channel", "unknown")

def metadata_path(ep): return ep/"metadata"/"youtube.json"

def chapter_source(ep):
    """Use a pipeline-produced chapter text/JSON file; never invent timestamps."""
    candidates = [p for p in ep.rglob("*") if p.is_file() and ("chapter" in p.name.lower() or "description" in p.name.lower())]
    for p in candidates:
        if p.suffix.lower() not in (".txt", ".md", ".json"): continue
        try:
            raw=p.read_text(encoding="utf-8")
            if p.suffix.lower()==".json":
                obj=json.loads(raw); raw=obj.get("chapters") or obj.get("youtube_chapters") or ""
                if isinstance(raw,list): raw="\\n".join(str(x.get("timestamp",x.get("time","")))+" "+str(x.get("title",x.get("label",""))) for x in raw)
            if re.search(r"(?:^|\\n)\\s*\\d{1,2}:\\d{2}(?::\\d{2})?\\s+\\S", str(raw)): return str(raw).strip(), str(p.relative_to(ep)).replace("\\\\","/")
        except Exception: pass
    return "", None

def replace_chapter_block(text, chapters):
    block = CHAPTER_START + "\\n" + chapters.strip() + "\\n" + CHAPTER_END
    pat = re.compile(re.escape(CHAPTER_START)+r".*?"+re.escape(CHAPTER_END), re.S)
    return pat.sub(block, text, count=1) if pat.search(text) else text.rstrip()+"\\n\\n"+block+"\\n"
def update_final_chapters(ep, artifact=""):
    """Patch the early YouTube metadata with final, pipeline-produced chapters.

    The initial metadata task intentionally runs before production. This second
    pass runs only after the final render is verified and replaces only the
    marked chapter block, preserving title, description prose, tags, and edits.
    """
    chapters, source = chapter_source(ep)
    if not chapters:
        raise RuntimeError("final chapter source unavailable")
    target = metadata_path(ep)
    old = load_json(target, {})
    if not target.is_file():
        raise RuntimeError("YouTube metadata file unavailable")
    merged = {**old, "description": replace_chapter_block(
        str(old.get("description", "")), chapters),
        "chapter_source": source,
        "chapters_updated_after_render": True,
        "updated_at": now(),
    }
    target.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    log_event(ep, "final_chapters_updated", source=source, artifact=str(artifact))
    return source

def log_event(ep, event, **data):
    ep.mkdir(parents=True, exist_ok=True)
    rec={"time":now(),"event":event,**data}
    with (ep/"events.jsonl").open("a",encoding="utf-8") as f:f.write(json.dumps(rec,separators=(",",":"))+"\n")

def workflow_event(w, event, **data):
    """Append an audit event without replacing the live workflow snapshot."""
    rec={"time":now(),"workflow_id":w.get("id"),"pipeline":w.get("pipeline"),"event":event,**data}
    w.setdefault("events", []).append(rec)
    w["events"]=w["events"][-500:]
    ep=workflow_episode_dir(w)
    if ep: log_event(ep,event,workflow_id=w.get("id"),**data)
    return rec

def load_workflow_events(w):
    events=list(w.get("events") or [])
    ep=workflow_episode_dir(w)
    if ep:
        p=ep/"events.jsonl"
        if p.is_file():
            for line in p.read_text(encoding="utf-8",errors="replace").splitlines()[-500:]:
                try: events.append(json.loads(line))
                except Exception: pass
    return events[-500:]

def _asset_library(w):
    """Return safe, searchable image refs from pipeline assets and episode files."""
    out=[]; seen=set(); cfg=PIPELINES.get(w.get("pipeline"),{})
    roots=[Path(cfg.get("root",ROOT)), workflow_episode_dir(w)]
    for root in roots:
        if not root or not root.exists(): continue
        for p in root.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in (".png",".jpg",".jpeg",".webp") or p.stat().st_size<1000: continue
            try: rel=str(p.relative_to(root)).replace('\\\\','/')
            except ValueError: rel=str(p)
            key=str(p.resolve()).lower()
            if key in seen: continue
            seen.add(key); out.append({"id":hashlib.sha1(key.encode()).hexdigest()[:16],"name":p.name,"path":str(p),"relative":rel,"kind":"image","size":p.stat().st_size})
            if len(out)>=1000: return out
    return out

def _shot_review(w):
    """Build a reviewable shot list from real persisted state, never fabricated text."""
    ep=workflow_episode_dir(w); candidates=[]
    if ep:
        for name in ("scene_board.json","shot_list.json","episode_manifest.json",".resume_state.json","image_ideas.json"):
            p=ep/name
            if p.is_file():
                obj=load_json(p,{})
                if isinstance(obj,list) and name=="image_ideas.json":
                    candidates.extend({"id":i,"prompt":v,"narration":"","refs":[]} for i,v in enumerate(obj) if isinstance(v,str))
                for key in ("shots","shot_list","scene_board","scenes"):
                    value=obj.get(key) if isinstance(obj,dict) else None
                    if isinstance(value,list): candidates.extend(value)
    shots=[]
    for i,s in enumerate(candidates):
        if not isinstance(s,dict): continue
        refs=s.get("image_refs") or s.get("refs") or s.get("references") or s.get("ref_paths") or []
        if isinstance(refs,str): refs=[refs]
        shots.append({"id":str(s.get("id") or s.get("shot_id") or s.get("narration_idx",i)),"index":i,"narration":s.get("narration") or s.get("narration_text") or s.get("sentence") or "","prompt":s.get("prompt") or s.get("scene") or s.get("shot_prompt") or "","character":s.get("character") or s.get("characters") or "NONE","shot_type":s.get("shot_type") or "","refs":[str(x) for x in refs],"is_character":bool(s.get("character") and str(s.get("character")).upper()!="NONE")})
    return shots

def notification_log(event_name, **data):
    p=ROOT/"control_notifications.jsonl"
    with p.open("a", encoding="utf-8") as f: f.write(json.dumps({"time":now(),"event":event_name,**data},separators=(",",":"))+"\n")

def load_json(p, default):
    try:return json.loads(p.read_text(encoding="utf-8"))
    except Exception:return default

def scan_episode(p):
    manifest = reconcile(p)
    count,size=folder_stats(p)
    files=[]
    for f in p.rglob("*"):
        if not f.is_file():continue
        rel=str(f.relative_to(p)).replace("\\","/")
        kind="other"
        if rel.startswith("images/") or f.suffix.lower() in (".png",".jpg",".jpeg",".webp"):kind="image"
        if rel.startswith("parallax/") or f.suffix.lower()==".mp4":kind="video"
        if f.suffix.lower()==".wav":kind="audio"
        files.append({"path":rel,"kind":kind,"size":f.stat().st_size})
    md=load_json(metadata_path(p), {})
    chapters, chapter_file = chapter_source(p)
    return {"id":p.name,"path":str(p),"pipeline":episode_pipeline(p),"state":manifest.get("stage", "complete" if any(x["kind"]=="video" for x in files) else "setup"),"channel":episode_channel(p),"file_count":count,"bytes":size,"size":human_size(size),"manifest":manifest,"metadata":md,"chapter_source":chapter_file,"chapters_available":bool(chapters),"files":files[:300],"updated":datetime.fromtimestamp(p.stat().st_mtime,timezone.utc).isoformat()}

def pixabay_configured():
    if os.getenv("PIXABAY_API_KEY"): return True
    # Pipeline copies are intentionally colocated with each pipeline, not at ROOT.
    candidates=[ROOT/"pixabay_music.py"]+[ROOT/x/"pixabay_music.py" for x in ("Debate Show","Lore Stories","Shorts","Guided Experiences")]
    for path in candidates:
        if not path.is_file(): continue
        try:
            import importlib.util
            spec=importlib.util.spec_from_file_location("pixabay_music_status",path)
            mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            if getattr(mod,"API_KEY",""): return True
        except Exception: continue
    return False

def service_status():
    import socket
    def port(port):
        s=socket.socket();s.settimeout(.15)
        try:s.connect(("127.0.0.1",port));return True
        except OSError:return False
        finally:s.close()
    discord_bots=False
    try:
        import importlib.util
        dp=ROOT/'Guided Experiences'/'discord_bot.py'
        if dp.exists():
            spec=importlib.util.spec_from_file_location('cp_discord_health',dp); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            discord_bots=bool(mod.test().get('ok'))
    except Exception: discord_bots=False
    return {"pockettts":port(8769),"lmstudio":port(1234),"stable_audio_3":any(port(x) for x in range(7860,7891)),"pixabay":pixabay_configured(),"discord_bots":discord_bots,"control":True}

def json_response(h, code, obj):
    raw=json.dumps(obj,ensure_ascii=False).encode()
    h.send_response(code);h.send_header("Content-Type","application/json; charset=utf-8");h.send_header("Content-Length",str(len(raw)));h.end_headers();h.wfile.write(raw)

IDEA_SCORING_PROFILES = {
    "documentary-style": {
        "dimensions": ["system_relevance", "evidence_potential", "hook_strength", "visual_production_fit"],
        "focus": "real or fictional stories about loopholes, hacks, exploits, arbitrage, or people beating systems; reward concrete mechanisms and strong visual documentary potential"
    },
    "documentary-style-shorts": {
        "dimensions": ["instant_hook", "retention_potential", "novelty", "short_form_visual_fit"],
        "focus": "a single immediately understandable money, loophole, or system-exploit story that can sustain a high-retention vertical short"
    },
    "crayon-diet": {
        "dimensions": ["debate_potential", "conflict", "comedic_energy", "cultural_relevance"],
        "focus": "a topic that four chaotic characters can argue from opposing positions while Big Tony can fairly score the exchange"
    },
    "consciousness-protocol": {
        "dimensions": ["relaxation_fit", "subconscious_depth", "narrative_sustainability", "listener_value"],
        "focus": "sleep, hypnosis, meditation, affirmations, visualization, subconscious exploration, or personal transformation; reward a topic that can sustain a long calming guided journey"
    }
}

def generate_llm_ideas(topic, articles, count=10, pipeline="documentary-style", source_mode="rss", series=None):
    """Generate and rank ideas using the selected channel's scoring profile."""
    count=max(1,min(30,int(count or 10)))
    profile=IDEA_SCORING_PROFILES.get(pipeline)
    if not profile:
        raise ValueError(f"No idea scoring profile configured for pipeline: {pipeline}")
    fictional=str(source_mode).lower()=="fictional"
    source="\n".join(f"- {a.get('title','')} | {a.get('description','')[:240]}" for a in (articles or [])[:30])
    instruction=("Generate original fictional story premises from the supplied title or angle. The selected title will become the story seed. Do not claim events are real and do not use RSS sources."
                 if fictional else "Generate factual ideas from the supplied sources. Do not invent facts; use only supplied sources.")
    dims=", ".join(profile["dimensions"])
    series_cfg=CP_SERIES.get(series) if pipeline=="consciousness-protocol" and series else None
    if pipeline=="consciousness-protocol" and not series_cfg:
        raise ValueError("A Guided Experiences series is required")
    series_context=(f"Selected series: {series_cfg['label']}\nSeries specification: {series_cfg.get('series_spec','')}\nVisual style: {series_cfg.get('visual_style','')}\nMusic style: {series_cfg.get('music_style','')}" if series_cfg else "")
    prompt=(f"Generate {count} {('fictional story' if fictional else 'factual')} video title ideas for the {pipeline} channel.\n"
            f"Channel scoring focus: {profile['focus']}.\n"
            f"Score every idea on these dimensions from 0 to 100: {dims}.\n"
            "Return JSON array only. Each item must contain a concise video title and a scores object with exactly those dimension keys. Do not write a hook, description, synopsis, story premise, outline, or production brief. The title is all the user sees before selection. "
            "Also include total_score as the arithmetic mean of the dimension scores. " + series_context + "\n" + instruction + "\n"
            f"Topic: {topic or '(choose from sources)'}\nSources:\n{source}")
    req=json.dumps({"model":os.environ.get("IDEA_MODEL",""),"messages":[
        {"role":"system","content":"You are a precise editorial idea selector. JSON only."},
        {"role":"user","content":prompt}],"temperature":0.35})
    try:
        r=urllib.request.Request("http://127.0.0.1:1234/v1/chat/completions",data=req.encode(),headers={"Content-Type":"application/json"})
        with urllib.request.urlopen(r,timeout=90) as resp: body=json.loads(resp.read().decode())
        text=body["choices"][0]["message"]["content"]
        text=re.sub(r"^```(?:json)?|```$","",text.strip(),flags=re.I|re.M).strip()
        data=json.loads(text)
        if isinstance(data,dict): data=data.get("ideas",[])
        out=[]
        dims=profile["dimensions"]
        for i,item in enumerate(data[:count]):
            raw_scores=item.get("scores") or {}
            scores={k:max(0,min(100,int(raw_scores.get(k,item.get(k+"_score",0)) or 0))) for k in dims}
            total=round(sum(scores.values())/len(dims)) if dims else 0
            item={**item,"id":f"idea-{i+1}","score":total,"total_score":total,"scores":scores,"scoring_profile":pipeline,"series":series}
            out.append(item)
        if out:return out
    except Exception as exc:
        print(f"[IDEAS] LLM generation failed: {type(exc).__name__}")
    return []

def discover_articles(feeds):
    try:
        from shared_rss import poll_validated_feeds
        rows=poll_validated_feeds(feeds or None)
        return [{"id":hashlib.sha1(r["link"].encode()).hexdigest()[:12],"title":r["title"],"source":urllib.parse.urlparse(r["feed"]).netloc,"url":r["link"],"description":r.get("description",""),"score":50} for r in rows]
    except Exception:
        articles=[]
        for feed in feeds:
            try:
                req=urllib.request.Request(feed,headers={"User-Agent":"SystemBreakers/1.0"})
                root=ET.fromstring(urllib.request.urlopen(req,timeout=15).read())
                for item in root.findall('.//item')[:30]:
                    title=(item.findtext('title') or '').strip(); link=(item.findtext('link') or '').strip(); source=urllib.parse.urlparse(feed).netloc
                    if title and link: articles.append({"id":hashlib.sha1(link.encode()).hexdigest()[:12],"title":title,"source":source,"url":link,"score":50})
            except Exception: continue
        return articles

def control_pid(pid,action):
        if not pid:return False
        try:
            pid=int(pid)
        except (TypeError,ValueError):
            return False
        if action=='stop':
            # Windows: terminate the whole subprocess tree. os.kill can report
            # success without stopping the child process launched by Python.
            if not pid_alive(pid):
                return True
            try:
                r=subprocess.run(['taskkill','/F','/T','/PID',str(pid)],capture_output=True,text=True)
                return r.returncode==0 or not pid_alive(pid)
            except Exception:
                return False
        if not pid_alive(pid):
            return False
        try:
            import ctypes
            h=ctypes.windll.kernel32.OpenProcess(0x1F0FFF,False,pid)
            if not h:return False
            fn=ctypes.windll.ntdll.NtSuspendProcess if action=='pause' else ctypes.windll.ntdll.NtResumeProcess
            ok=fn(h)==0; ctypes.windll.kernel32.CloseHandle(h); return ok
        except Exception:return False
class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*a,**kw):super().__init__(*a,directory=str(ROOT),**kw)
    def log_message(self, fmt,*args): pass
    def do_GET(self):
        u=urllib.parse.urlparse(self.path)
        if u.path=="/api/health":return json_response(self,200,{"ok":True,"services":service_status(),"youtube":auth_states()})
        if u.path=="/api/auth/status":return json_response(self,200,{"channels":[{"id":k,**v,"auth":auth_state(k)} for k,v in CHANNELS.items()]})
        if u.path=="/api/dashboard":
            stats={}
            for channel,cfg in CHANNELS.items():
                count=sum(1 for p in ep_dirs() if scan_episode(p).get("channel")==channel)
                try: live=auth_call(channel,"stats")
                except Exception: live={"ok":False,"status":"unavailable"}
                stats[channel]={"label":cfg["label"],"episodes":live.get("episodes",count),"shorts":live.get("shorts",0),**live}
            return json_response(self,200,{"channels":stats,"workflows":[w for w in WORKFLOWS.values() if w.get("pipeline") in PIPELINES]})
        if u.path=="/api/pipelines":
            pipes={k:{key:(str(val) if isinstance(val,Path) else val) for key,val in {**v,"script":str(v["script"]),"setup_schema":setup_schema_for(k,SETUP_SCHEMAS.get(k,{}))}.items()} for k,v in PIPELINES.items()}
            return json_response(self,200,{"pipelines":pipes,"channels":CHANNELS,"setup_schemas":SETUP_SCHEMAS,"consciousness_protocol_series":{k:{"label":v.get("label"),"voice":v.get("voice"),"visual_style":v.get("visual_style"),"music_style":v.get("music_style")} for k,v in CP_SERIES.items()}})
        if u.path=="/api/workflows": return json_response(self,200,{"workflows":list(WORKFLOWS.values())})
        if u.path=="/api/queue":
            queued=sorted((w for w in WORKFLOWS.values() if w.get("stage")=="queued"),key=lambda w:w.get("queued_at",w.get("created_at","")))
            active=[w for w in WORKFLOWS.values() if w.get("stage") in ("running","waiting","rendering")]
            uploading=[w for w in WORKFLOWS.values() if w.get("stage")=="uploading"]
            return json_response(self,200,{"active_generation":active[0] if active else None,"queued":[{"workflow_id":w.get("id"),"pipeline":w.get("pipeline"),"queued_at":w.get("queued_at"),"position":i+1} for i,w in enumerate(queued)],"uploading":[{"workflow_id":w.get("id"),"pipeline":w.get("pipeline")} for w in uploading]})
        if u.path=="/api/resumable":
            items=[]
            for pipe,cfg in PIPELINES.items():
                root=cfg.get("root",ROOT)
                for p in root.glob(".resume_state*.json"):
                    if p.name.endswith('.bak'): continue
                    try:
                        st=json.loads(p.read_text(encoding="utf-8")); items.append({"id":p.stem,"pipeline":pipe,"episode_num":st.get("episode_num"),"stage":st.get("stage","unknown"),"path":str(p),"topic":st.get("topic","")})
                    except Exception: pass
                batch=root/".batch_state.json"
                if batch.is_file():
                    try:
                        st=json.loads(batch.read_text(encoding="utf-8")); items.append({"id":batch.stem,"pipeline":pipe,"episode_num":st.get("episode_num"),"stage":"batch","path":str(batch),"topic":st.get("topic","")})
                    except Exception: pass
                if pipe=="consciousness-protocol":
                    try:
                        for fw in (_cp_mod._scan_unfinished() if _cp_mod else []):
                            ep_num=int(fw.get("episode_num") or 0)
                            fw_path=Path(_cp_mod._episode_dir(ep_num))/"framework.json"
                            items.append({"id":f"cp-ep{ep_num:03d}","pipeline":pipe,"episode_num":ep_num,"stage":"resume","path":str(fw_path),"topic":fw.get("title",fw.get("slug",""))})
                    except Exception: pass
            return json_response(self,200,{"resumable":items})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/events"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            q=urllib.parse.parse_qs(u.query); events=load_workflow_events(w)
            try: since=max(0,int(q.get("since",[0])[0] or 0))
            except (TypeError,ValueError): since=0
            return json_response(self,200,{"workflow_id":wid,"events":events[since:],"next_since":len(events)})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/shot-review"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            shots=_shot_review(w); assets=_asset_library(w)
            return json_response(self,200,{"workflow_id":wid,"shots":shots,"assets":assets,"editable":w.get("stage") in ("setup","selected","shot-review","waiting")})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/preview"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            q=urllib.parse.parse_qs(u.query)
            return json_response(self,200,workflow_preview_payload(w,q.get("task",[""])[0],q.get("since",[0])[0]))
        if u.path.startswith("/api/workflow/"):
            wid=safe_id(u.path.rsplit('/',1)[-1]); w=workflow_state(wid)
            return json_response(self,200,w) if w else json_response(self,404,{"error":"workflow_not_found"})
        if u.path=="/api/discover":
            q=urllib.parse.parse_qs(u.query); feeds=q.get("feed",RSS_DEFAULTS); return json_response(self,200,{"ok":True,"articles":discover_articles(feeds),"explicit":True})
        if u.path=="/api/episodes":
            pipe=safe_id(urllib.parse.parse_qs(u.query).get("pipeline",[""])[0])
            eps=[scan_episode(p) for p in ep_dirs()]
            return json_response(self,200,{"episodes":[e for e in eps if not pipe or e["pipeline"]==pipe]})
        if u.path=="/api/schedule":
            return json_response(self,200,{"timezone":"Australia/Melbourne","jobs":scheduled_jobs()})
        if u.path=="/api/calendar":
            q=urllib.parse.parse_qs(u.query); today=datetime.now(MELBOURNE); year=int(q.get("year",[today.year])[0]); month=int(q.get("month",[today.month])[0]);
            days=[]
            for week in calendar.Calendar(firstweekday=0).monthdayscalendar(year,month):
                days.append([{"day":d,"date":f"{year:04d}-{month:02d}-{d:02d}" if d else None,"jobs":[j for j in scheduled_jobs() if d and j.get("local_datetime","").startswith(f"{year:04d}-{month:02d}-{d:02d}")]} for d in week])
            return json_response(self,200,{"year":year,"month":month,"timezone":"Australia/Melbourne","weeks":days})
        if u.path.startswith("/api/episode/"):
            ident=safe_id(u.path.rsplit("/",1)[-1])
            p=next((x for x in ep_dirs() if x.name==ident),None)
            return json_response(self,200,scan_episode(p) if p else {"error":"not_found"}) if p else json_response(self,404,{"error":"not_found"})
        if u.path == "/api/library-asset":
            raw=urllib.parse.unquote(urllib.parse.parse_qs(u.query).get("path",[""])[0])
            target=Path(raw).resolve()
            allowed=[Path(cfg.get("root",ROOT)).resolve() for cfg in PIPELINES.values()]
            if not target.is_file() or not any(target==r or r in target.parents for r in allowed): return json_response(self,404,{"error":"not_found"})
            ctype={".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".webp":"image/webp"}.get(target.suffix.lower(),"application/octet-stream")
            raw_bytes=target.read_bytes(); self.send_response(200); self.send_header("Content-Type",ctype); self.send_header("Content-Length",str(len(raw_bytes))); self.end_headers(); self.wfile.write(raw_bytes); return
        if u.path == "/api/asset":
            q=urllib.parse.parse_qs(u.query); ep=safe_id(q.get("episode",[""])[0]); rel=q.get("path",[""])[0]
            base=next((x for x in ep_dirs() if x.name==ep),None)
            if not base:return json_response(self,404,{"error":"not_found"})
            target=(base/rel).resolve()
            if base.resolve() not in target.parents or not target.is_file():return json_response(self,404,{"error":"not_found"})
            ctype={".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".webp":"image/webp",".mp4":"video/mp4",".webm":"video/webm",".wav":"audio/wav",".mp3":"audio/mpeg",".m4a":"audio/mp4",".ogg":"audio/ogg"}.get(target.suffix.lower(),"application/octet-stream")
            raw=target.read_bytes();self.send_response(200);self.send_header("Content-Type",ctype);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw);return
        if u.path=="/api/logs":
            lines=[]
            for p in ep_dirs():
                for f in p.rglob("*.log"):
                    try:lines += [f"[{p.name}] {x}" for x in f.read_text(errors="replace").splitlines()[-MAX_LOG:]]
                    except OSError:pass
            return json_response(self,200,{"lines":lines[-MAX_LOG:]})
        if u.path == "/api/auth/channels":
            return json_response(self,200,{"channels":[{"id":k,**v,"status":"unknown"} for k,v in CHANNELS.items()]})
        if u.path == "/api/youtube/playlists":
            channel=safe_id(urllib.parse.parse_qs(u.query).get("channel",[""])[0])
            labels={"documentary-style":["Documentary Style Episodes","Short Documentary Clips"],"crayon-diet":["Debate Show","Lore Stories"],"consciousness-protocol":["Guided Experiences"]}.get(channel,[])
            try:
                live=playlist_call(channel)
            except Exception: live={"ok":False,"playlists":[]}
            if live.get("ok") and live.get("playlists"):
                return json_response(self,200,{"channel":channel,**live,"api_supported":True})
            return json_response(self,200,{"channel":channel,"playlists":[{"id":"manual:"+re.sub(r'[^a-z0-9]+','-',x.lower()).strip('-'),"title":x,"source":"local-pipeline-default","manual":True} for x in labels],"api_supported":False,"fallback_reason":live.get("status","oauth_unavailable")})
        if u.path == "/api/notifications":
            items=[]; p=ROOT/"control_notifications.jsonl"
            if p.exists():
                for line in p.read_text(encoding="utf-8",errors="replace").splitlines()[-50:]:
                    try: items.append(json.loads(line))
                    except Exception: pass
            return json_response(self,200,{"notifications":items})
        return super().do_GET()
    def do_POST(self):
        u=urllib.parse.urlparse(self.path); body=self.rfile.read(int(self.headers.get("Content-Length",0)) or 0)
        try:data=json.loads(body or b"{}")
        except Exception:data={}
        if u.path == "/api/ideas":
            mode=str(data.get("source_mode","rss")).lower(); articles=discover_articles(RSS_DEFAULTS) if mode=="rss" else []
            ideas=generate_llm_ideas(str(data.get("topic") or data.get("source_value") or ""),articles,int(data.get("count",10) or 10),str(data.get("pipeline","documentary-style")),mode,data.get("series"))
            return json_response(self,200,{"ok":True,"articles":articles,"ideas":ideas})

        if u.path == "/api/notifications/clear":
            p=ROOT/"control_notifications.jsonl"
            try:
                if p.exists(): p.write_text("",encoding="utf-8")
                return json_response(self,200,{"ok":True,"notifications":[]})
            except OSError:
                return json_response(self,500,{"ok":False,"error":"notifications_clear_failed"})
        if u.path == "/api/resume/delete":
            raw_path = str(data.get("path", "")).strip()
            target=Path(raw_path).resolve()
            if data.get("confirm") is not True:
                return json_response(self,400,{"error":"confirmation_required"})
            root=ROOT.resolve()
            # Resume setup entries point at root-level .resume_state files, but
            # the actual resumable artifacts live in episodes/epNNN/. Resolve
            # that state file to the episode directory before deleting. The old
            # code used target.parent (the project root), then rejected it or
            # left the resume state visible after a failed delete.
            folder = None
            m_state = re.search(r"\.resume_state\.ep(\d+)\.json$", target.name, re.I)
            if m_state:
                wanted = f"ep{int(m_state.group(1)):03d}"
                # Locate the pipeline from the state file's parent. Each of the
                # five pipelines has its own root/episodes directory.
                pipeline_root = next(
                    (Path(cfg.get("root", ROOT)).resolve()
                     for cfg in PIPELINES.values()
                     if Path(cfg.get("root", ROOT)).resolve() == target.parent),
                    None,
                )
                if pipeline_root is not None:
                    episodes_root = pipeline_root / "episodes"
                    folder = next(
                        (p for p in episodes_root.glob("ep*")
                         if p.name.lower() == wanted.lower()),
                        episodes_root / wanted,
                    )
                else:
                    folder = target
            elif target.is_file() or target.name.startswith("."):
                folder = target.parent
            else:
                folder = target
            # Root-level resume state files are safe to remove only when they
            # belong to a configured pipeline root. Resolve their episode folder
            # when present, otherwise remove the stale state entry itself.
            pipeline_roots={Path(cfg.get("root",ROOT)).resolve() for cfg in PIPELINES.values()}
            if m_state and target.parent in pipeline_roots:
                wanted=f"ep{int(m_state.group(1)):03d}"
                episodes_root=target.parent/"episodes"
                episode=next((p for p in episodes_root.glob("ep*") if p.name.lower()==wanted.lower()),None)
                if episode and episode.exists():
                    count,size=folder_stats(episode); shutil.rmtree(episode)
                else: count,size=0,0
                target.unlink(missing_ok=True); target.with_suffix(target.suffix+".bak").unlink(missing_ok=True)
                return json_response(self,200,{"ok":True,"deleted":str(episode or target),"file_count":count,"size":human_size(size)})
            if not str(folder).lower().startswith(str(root).lower()) or not re.match(r"^ep\d+",folder.name,re.I):
                return json_response(self,400,{"error":"invalid_resume_directory"})
            if not folder.exists():
                # Still remove the root-level state file when its episode folder
                # has already gone, so stale Resume setup entries disappear.
                pipeline_roots = {
                    Path(cfg.get("root", ROOT)).resolve()
                    for cfg in PIPELINES.values()
                }
                if target.is_file() and target.parent in pipeline_roots:
                    target.unlink(missing_ok=True)
                    target.with_suffix(target.suffix + ".bak").unlink(missing_ok=True)
                    return json_response(self,200,{"ok":True,"deleted":str(target),"file_count":0,"size":"0 B"})
                return json_response(self,404,{"error":"not_found"})
            count,size=folder_stats(folder)
            shutil.rmtree(folder)
            # Delete the corresponding root-level resume state and backup too.
            if m_state:
                target.unlink(missing_ok=True)
                target.with_suffix(target.suffix + ".bak").unlink(missing_ok=True)
            return json_response(self,200,{"ok":True,"deleted":str(folder),"file_count":count,"size":human_size(size)})
        if u.path.startswith("/api/episode/") and u.path.endswith("/delete"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            if data.get("confirm") is not True:return json_response(self,400,{"error":"confirmation_required"})
            count,size=folder_stats(p); log_event(p,"episode_delete_requested",file_count=count,bytes=size)
            shutil.rmtree(p); return json_response(self,200,{"ok":True,"deleted":ident,"file_count":count,"size":human_size(size)})
        if u.path.startswith("/api/episode/") and u.path.endswith("/upload-preflight"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            md=load_json(metadata_path(p),{}); video=next((x for x in (p/"video").glob("*.mp4") if x.is_file() and x.stat().st_size>5000),None) if (p/"video").is_dir() else None
            checks={"metadata":bool(str(md.get("title","")).strip() and str(md.get("description","")).strip()),"media":bool(video),"thumbnail":bool(md.get("thumbnail_path") and Path(str(md["thumbnail_path"])).is_file()),"approval":bool(data.get("approval"))}; blockers=[k for k,v in checks.items() if not v]; state="ready" if not blockers else "blocked"; payload={"upload_state":state,"checks":checks,"blockers":blockers,"updated_at":now()}
            p.joinpath("metadata").mkdir(exist_ok=True); p.joinpath("metadata","upload_preflight.json").write_text(json.dumps(payload,indent=2),encoding="utf-8"); log_event(p,"upload_preflight",state=state,blockers=blockers); return json_response(self,200,{"ok":not blockers,**payload})
        if u.path.startswith("/api/episode/") and u.path.endswith("/metadata"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            p.joinpath("metadata").mkdir(exist_ok=True); target=metadata_path(p); old=load_json(target,{})
            merged={**old,**data,"updated_at":now(),"source":"user"}; target.write_text(json.dumps(merged,indent=2),encoding="utf-8");log_event(p,"metadata_saved",fields=list(data));return json_response(self,200,{"ok":True,"metadata":merged})
        if u.path.startswith("/api/episode/") and u.path.endswith("/fix-chapters"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            chapters, source=chapter_source(p)
            if not chapters:return json_response(self,409,{"error":"chapter_source_unavailable","message":"No pipeline-produced chapter file was found; user text was not changed."})
            target=metadata_path(p); old=load_json(target,{})
            desc=str(old.get("description", "")); merged={**old,"description":replace_chapter_block(desc,chapters),"chapter_source":source,"updated_at":now(),"source":"chapter-fix"}
            target.parent.mkdir(exist_ok=True); target.write_text(json.dumps(merged,indent=2),encoding="utf-8"); log_event(p,"chapters_fixed",source=source)
            return json_response(self,200,{"ok":True,"metadata":merged,"source":source,"preserved_user_text":True})
        if u.path.startswith("/api/episode/") and u.path.endswith("/reject"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            asset=str(data.get("asset","")).replace('\\','/')
            if not asset or asset.startswith('/') or '..' in Path(asset).parts:return json_response(self,400,{"error":"invalid_asset"})
            return json_response(self,200,{"ok":True,"rejection":record_rejection(p,asset,str(data.get("reason","rejected")))})
        if u.path.startswith("/api/episode/") and u.path.endswith("/regenerate"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            prior=str(data.get('prior_prompt','')).strip(); sentence=str(data.get('sentence','')).strip(); pair=str(data.get('sentence_pair','')).strip()
            if not prior or not sentence:return json_response(self,400,{"error":"prior_prompt_and_sentence_required"})
            rej=load_json(manifest_path(p),{}).get('rejections',[])
            prompt=f"Rewrite this image prompt for the narrated sentence. Return ONLY the new prompt.\nPrior prompt: {prior}\nSentence: {sentence}\nSentence pair/context: {pair}\nRejection context: {json.dumps(rej[-5:],ensure_ascii=False)}"
            try:
                req=urllib.request.Request('http://127.0.0.1:1234/v1/chat/completions',json.dumps({'model':data.get('model','local-model'),'messages':[{'role':'user','content':prompt}],'temperature':0.7}).encode(),{'Content-Type':'application/json'})
                out=json.loads(urllib.request.urlopen(req,timeout=90).read()); new=str(out['choices'][0]['message']['content']).strip()
            except Exception as exc:return json_response(self,502,{"error":"llm_regeneration_failed","detail":str(exc)})
            if not new or new.casefold()==prior.casefold():return json_response(self,422,{"error":"prompt_must_change"})
            manifest_event(p,'prompt_regenerated',asset=data.get('asset',''),old_prompt=prior,new_prompt=new)
            m=load_json(manifest_path(p),{}); asset=str(data.get('asset','')).replace('\\','/')
            target=(p/asset).resolve()
            if p.resolve() not in target.parents or not target.is_file():return json_response(self,404,{"error":"asset_not_found"})
            target.unlink()
            dependents=[]
            for rel,rec in m.setdefault('assets',{}).items():
                if rel==asset: rec.update({'status':'queued_for_regeneration','stale':False,'prompt':new})
                elif rel.startswith('parallax/') or rel.startswith('render/') or rel.endswith('.mp4'):
                    rec.update({'status':'stale','stale':True}); dependents.append(rel)
            save_manifest(p,m); manifest_event(p,'image_regeneration_dependents_stale',asset=asset,dependents=dependents)
            return json_response(self,200,{"ok":True,"prompt":new})
        if u.path in ("/api/auth/ping","/api/auth/verify","/api/auth/url","/api/auth/exchange"):
            channel=safe_id(data.get("channel",""))
            if channel not in CHANNELS:return json_response(self,400,{"error":"unknown_channel"})
            try:
                action={"/api/auth/ping":"verify","/api/auth/verify":"verify","/api/auth/url":"url","/api/auth/exchange":"exchange"}[u.path]
                if action=="exchange" and not str(data.get("code","")).strip():return json_response(self,400,{"error":"code_required"})
                result=auth_call(channel,action,data.get("code")); update_auth_state(channel,result)
                if action in ("verify","exchange") and not result.get("ok"): notification_log("youtube_auth_failed",channel=channel,status=result.get("status","failed"))
                return json_response(self,200,result)
            except Exception as exc:return json_response(self,502,{"ok":False,"status":"auth_failed","error_type":type(exc).__name__})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/shot-review"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            if w.get("stage") not in ("setup","selected","shot-review","waiting"):
                return json_response(self,409,{"error":"shot_review_locked","message":"Shot references can only be edited before image generation starts."})
            shots=data.get("shots")
            if not isinstance(shots,list): return json_response(self,400,{"error":"shots_array_required"})
            w["shot_review"]={"shots":shots,"updated_at":now(),"approved":bool(data.get("approved"))}
            review_dir=ROOT/".workflow_shot_reviews"; review_dir.mkdir(exist_ok=True)
            review_path=review_dir/(wid+".json"); review_path.write_text(json.dumps(w["shot_review"],indent=2,ensure_ascii=False),encoding="utf-8")
            w["shot_review_file"]=str(review_path)
            w["stage"]="shot-review" if not data.get("approved") else "selected"
            workflow_event(w,"shot_review_saved",shot_count=len(shots),approved=bool(data.get("approved")))
            w.setdefault("logs",[]).append({"time":now(),"message":f"Shot reference review saved for {len(shots)} shots."})
            save_workflows(); return json_response(self,200,{"ok":True,"workflow":w,"review":w["shot_review"]})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/confirm"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            action=safe_id(data.get("action","")); allowed=("production","sandbox","regenerate","upload","delete","stop")
            if action not in allowed or data.get("confirm") is not True:return json_response(self,400,{"error":"explicit_confirmation_required","allowed_actions":allowed})
            w.setdefault("confirmations",{})[action]={"time":now(),"scope":data.get("scope","")}
            workflow_event(w,"action_confirmed",action=action,scope=data.get("scope","")); save_workflows()
            return json_response(self,200,{"ok":True,"workflow":w})
        if u.path=="/api/workflow/resume":
            ep=int(data.get("episode_num") or 0); path=PIPELINES["crayon-lore"]["root"] / f".resume_state.ep{ep:03d}.json"
            if not path.is_file(): return json_response(self,404,{"error":"resume_state_not_found","episode_num":ep})
            try: st=json.loads(path.read_text(encoding="utf-8"))
            except Exception: return json_response(self,500,{"error":"resume_state_invalid"})
            wid=uuid.uuid4().hex; regen=dict(data.get("regenerate") or {}); dep={"script":"story_bible","story_bible":"shot_list","shot_list":"tts","tts":"images","images":"parallax","chapter_cards":"chapter_card_parallax","parallax":"video_render","chapter_card_parallax":"video_render","music":"video_render"}
            for src,dst in dep.items():
                if regen.get(src): regen[dst]=True
            if regen.get("shot_list"):
                regen.update({"scene_board":True,"tts":True,"images":True,"parallax":True,"video_render":True})
            if regen.get("scene_board"):
                regen.update({"tts":True,"images":True,"parallax":True,"video_render":True})
            if regen.get("tts"):
                regen.update({"images":True,"parallax":True,"video_render":True})
            if regen.get("images"):
                regen.update({"parallax":True,"video_render":True})
            if regen.get("parallax") or regen.get("music") or regen.get("chapter_card_parallax"):
                regen["video_render"]=True
            values={"episode_num":ep,"story_source":"file","story_value":st.get("article_url","") or st.get("topic","") ,"resume_disk_state":str(path),"resume_from_task":"saved-state","upload_to_youtube":"no","regen_options":regen,"regen_shots":"yes" if regen.get("images") else "no","regen_chapters":"yes" if regen.get("chapter_cards") else "no"}
            w={"id":wid,"pipeline":"crayon-lore","values":values,"resume_episode":ep,"resume_state":str(path),"stage":"setup","progress":0,"logs":[{"time":now(),"message":f"Resume prepared for Lore Stories Episode #{ep:03d} from {path.name}."}],"articles":[],"ideas":[],"selected_article":None,"selected_idea":None,"created_at":now()}
            WORKFLOWS[wid]=w; save_workflows(); return json_response(self,201,w)
        if u.path.startswith("/api/workflow/") and u.path.count("/")==3 and u.path!="/api/workflow/start" and u.path!="/api/workflow/resume":
            wid=safe_id(u.path.split("/")[3]); action=safe_id(data.get("action", "")); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            if action not in ("pause","resume","stop","delete","cancel","retry"):return json_response(self,400,{"error":"invalid_action"})
            if action=="retry":
                if w.get("stage") not in ("failed","stopped","cancelled"):return json_response(self,409,{"error":"only_failed_workflows_can_be_retried"})
                w["stage"]="queued"; w["queued_at"]=now(); w["retry_count"]=int(w.get("retry_count",0))+1; w["error"]=""; w.setdefault("logs",[]).append({"time":now(),"message":f"Retry {w['retry_count']} queued in FIFO order."}); workflow_event(w,"generation_retry_queued",retry_count=w["retry_count"]); save_workflows(); return json_response(self,200,w)
            if action=="cancel":
                if w.get("stage")!="queued":return json_response(self,409,{"error":"only_queued_workflows_can_be_cancelled"})
                w["stage"]="cancelled"; w["cancelled_at"]=now(); w.setdefault("logs",[]).append({"time":now(),"message":"Removed from the generation queue before pipeline start."}); workflow_event(w,"generation_cancelled"); save_workflows(); return json_response(self,200,w)
            if action=="delete":
                if w.get("pid"): control_pid(w.get("pid"),"stop")
                WORKFLOWS.pop(wid,None); save_workflows(); return json_response(self,200,{"ok":True,"deleted":True,"workflow_id":wid})
            if not control_pid(w.get("pid"),action if action!="stop" else "stop"):return json_response(self,409,{"error":"process_control_failed","action":action})
            w["stage"]={"pause":"paused","resume":"running","stop":"stopped"}[action]; w["logs"].append({"time":now(),"message":f"Workflow {action} requested."}); save_workflows(); return json_response(self,200,w)
        if u.path == "/api/workflow/start":
            pipe=safe_id(data.get("pipeline", "")); existing=workflow_state(safe_id(data.get("workflow_id", ""))) if data.get("workflow_id") else None
            if existing:
                return json_response(self,200,existing)
            schema=SETUP_SCHEMAS.get(pipe)
            if not schema:return json_response(self,400,{"error":"unknown_pipeline"})
            values=data.get("values") or {q["id"]:q.get("default","") for q in schema["questions"]}; is_disk_resume=bool(values.get("resume_disk_state")); missing=[] if is_disk_resume else [q["id"] for q in schema["questions"] if q.get("required") and not str(values.get(q["id"],"")).strip()]
            if missing:return json_response(self,400,{"error":"required_fields_missing","fields":missing})
            wid=uuid.uuid4().hex; w={"id":wid,"pipeline":pipe,"values":values,"article_paras":preview_story_paragraphs(values) if pipe=="crayon-lore" else [],"stage":"setup","progress":0,"logs":[{"time":now(),"message":"Setup saved. No production work started."}],"articles":[],"ideas":[],"selected_article":None,"selected_idea":None,"created_at":now()}
            with LOCK: WORKFLOWS[wid]=w; save_workflows()
            return json_response(self,201,w)
        if u.path.startswith("/api/workflow/") and u.path.endswith("/discover"):
            wid=safe_id(u.path.split('/')[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            feeds=(w["values"].get("rss_feeds") or RSS_DEFAULTS); feeds=[feeds] if isinstance(feeds,str) else feeds
            arts=discover_articles(feeds); w.update({"stage":"discovery","progress":20,"articles":arts}); w["logs"].append({"time":now(),"message":f"RSS discovery completed: {len([a for a in arts if 'title' in a])} articles."}); save_workflows(); return json_response(self,200,w)
        if u.path.startswith("/api/workflow/") and u.path.endswith("/select"):
            wid=safe_id(u.path.split('/')[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            if "idea_id" in data:w["selected_idea"]=data["idea_id"]
            if "article_id" in data:w["selected_article"]=data["article_id"]
            w["stage"]="selected"; w["progress"]=35; w["logs"].append({"time":now(),"message":"Selection saved; workflow is resumable."}); save_workflows(); return json_response(self,200,w)
        if u.path.startswith("/api/workflow/") and u.path.endswith("/ideas"):
            wid=safe_id(u.path.split('/')[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            topic=w["values"].get("topic","") or w["values"].get("subject","") or w["values"].get("source_value","")
            count=w["values"].get("idea_count",10)
            mode=str(w["values"].get("source_mode","rss")).lower()
            articles=w.get("articles",[]) if mode!="rss" else w.get("articles",[])
            ideas=generate_llm_ideas(topic,articles,count,w.get("pipeline",pipe),mode)
            if not ideas:
                if w.get("pipeline")=="consciousness-protocol":
                    fallback_topic=topic.strip() or "A guided journey into deep relaxation, sleep, and subconscious transformation"
                    ideas=[{"id":"cp-fallback-1","title":fallback_topic,"topic":fallback_topic,"score":10,"description":"A production-ready Guided Experiences episode idea generated from the configured channel brief."}]
                    w["logs"].append({"time":now(),"message":"LLM returned no ideas; using the configured Guided Experiences fallback idea."})
                else:
                    return json_response(self,503,{"error":"idea_generation_failed","message":"LM Studio returned no valid ideas."})
            w.update({"stage":"ideas","progress":45,"ideas":ideas}); w["logs"].append({"time":now(),"message":f"LLM generated {len(ideas)} scored ideas. Production has not started."}); save_workflows(); return json_response(self,200,w)
        if u.path=="/api/run":
            pipe=safe_id(data.get("pipeline", "")); cfg=PIPELINES.get(pipe)
            wid=safe_id(data.get("workflow_id", ""))
            if not cfg:return json_response(self,400,{"error":"unknown_pipeline"})
            # Preflight gate is explicit: this control plane does not launch before auth acknowledgment.
            resume_workflow=WORKFLOWS.get(safe_id(data.get("workflow_id","")),{})
            is_resume=bool(resume_workflow.get("resume_episode") or (resume_workflow.get("values") or {}).get("resume_disk_state") or (resume_workflow.get("values") or {}).get("resume_from_task"))
            run_values=resume_workflow.get("values") or data.get("values") or {}
            if str(run_values.get("run_mode", "production")).lower()=="sandbox":
                run_values={**run_values,"upload_to_youtube":"no","sandbox":"1"}
                if resume_workflow: resume_workflow["values"]={**(resume_workflow.get("values") or {}),"upload_to_youtube":"no","sandbox":"1"}
            source_mode=str(run_values.get("source_mode","rss")).lower()
            selected_idea=str(run_values.get("selected_idea","")).strip()
            if (not is_resume and pipe in ("documentary-style","documentary-style-shorts","crayon-diet","consciousness-protocol")
                    and source_mode in ("rss","fictional") and not selected_idea):
                return json_response(self,409,{"error":"idea_selection_required","message":"Generate and select an idea before production. Explicit manual/file/URL sources may run without an idea card.","pipeline":pipe})
            if not is_resume and generation_active(wid):
                if not wid:return json_response(self,400,{"error":"workflow_id_required_for_queue"})
                w=workflow_state(wid); w["stage"]="queued"; w["queued_at"]=now(); w.setdefault("logs",[]).append({"time":now(),"message":"Queued behind the active generation. FIFO order is preserved."}); workflow_event(w,"generation_queued",queue_position=sum(1 for x in WORKFLOWS.values() if x.get("stage")=="queued")+1); save_workflows()
                return json_response(self,202,{"ok":True,"status":"queued","workflow_id":wid,"queue_position":sum(1 for x in WORKFLOWS.values() if x.get("stage")=="queued")})
            if data.get("auth_preflight") is not True and not is_resume:return json_response(self,409,{"error":"auth_preflight_required","channel":cfg["channel"]})
            current=auth_state(cfg["channel"])
            if not is_resume and current.get("status") not in ("connected",):
                try:
                    result=auth_call(cfg["channel"],"verify"); update_auth_state(cfg["channel"],result)
                    if not result.get("ok") and pipe != "consciousness-protocol":
                        return json_response(self,401,{"error":"youtube_auth_required","channel":cfg["channel"]})
                except Exception:
                    if pipe != "consciousness-protocol":
                        return json_response(self,401,{"error":"youtube_auth_required","channel":cfg["channel"]})
            if not cfg["script"].exists():return json_response(self,404,{"error":"script_not_found","path":str(cfg["script"])})
            run_env=os.environ.copy()
            run_env["PYTHONPATH"]=str(ROOT)+os.pathsep+run_env.get("PYTHONPATH","")
            # Webapp runs must use the real Pixabay bed path, never the test-suite
            # voice-only override. All pipeline copies share this cache.
            run_env.update({"MUSIC_BACKEND":"pixabay","PIXABAY_MUSIC_CACHE":str(ROOT/"pixabay music")})
            if pipe == "consciousness-protocol" and auth_state(cfg["channel"]).get("status") != "connected":
                run_env["WEB_UPLOAD_TO_YOUTUBE"]="0"
                run_env["UPLOAD_TO_YOUTUBE"]="0"
            # Five concurrent calls avoids saturating shared remote image capacity.
            run_env.update({"CODEX_IMAGE_TIMEOUT":"300","CODEX_FLUSH_WAIT":"30","IMAGE_CONCURRENCY":"5"})
            if pipe=="crayon-lore":
                vals=WORKFLOWS.get(safe_id(data.get("workflow_id","")),{}).get("values",{})
                _cw=workflow_state(safe_id(data.get("workflow_id",""))) or {}
                _is_cl_resume=bool(_cw.get("resume_episode") or vals.get("resume_disk_state") or vals.get("resume_from_task"))
                _cl_ep_match=re.search(r"ep(\d+)",str(vals.get("resume_disk_state", "")),re.I)
                _cl_ep=str(vals.get("episode_num") or (_cl_ep_match.group(1) if _cl_ep_match else pipeline_next_episode("crayon-lore")))
                run_env.update({
                    "WEB_RUN":"1", "WEB_BATCH_COUNT":"1",
                    "WEB_RESUME":"1" if _is_cl_resume else "0",
                    "SKIP_RESUME_MENU":"1",
                    "WEB_EPISODE":_cl_ep,
                    "EPISODE_RESUME":_cl_ep if _is_cl_resume else "",
                    "LORE_FILE":str(vals.get("story_value", "")),
                    "WEB_SOURCE_MODE":str(vals.get("story_source","file")),
                    "WEB_SOURCE_VALUE":str(vals.get("story_value","")),
                    "WEB_TOPIC":str(vals.get("topic", "")),
                    "WEB_SELECTED_IDEA":str(vals.get("selected_idea", "")),
                    "UPLOAD_TO_YOUTUBE":"1" if str(vals.get("upload_to_youtube","yes")).lower() in ("yes","y","1","true") else "0",
                    "YOUTUBE_UPLOAD_ENABLED":"1" if str(vals.get("upload_to_youtube","yes")).lower() in ("yes","y","1","true") else "0",
                    "WEB_UPLOAD_TO_YOUTUBE":"1" if str(vals.get("upload_to_youtube","yes")).lower() in ("yes","y","1","true") else "0",
                    "RESUME_REGEN_OPTIONS":json.dumps(vals.get("regen_options",{})),
                    "RESOLUTION":str(vals.get("resolution","1440p")),
                    "THUMBNAIL_BACKEND":str(vals.get("thumbnail_backend","codex")),
                    "THUMBNAIL_MODEL":str(vals.get("thumbnail_model","gpt-image-2")),
                    "IMAGE_BACKEND":str(vals.get("image_backend","codex")),
                    "IMAGE_MODEL":"gpt-image-2" if str(vals.get("image_backend","codex"))=="codex" else str(vals.get("image_model","")),
                    "CRAYON_LORE_USE_CHARACTER_REFS":"1",
                    "STYLE":str(vals.get("style","arcane")),
                    "REGEN_IMAGES":"1" if str(vals.get("regen_shots","no")).lower() in ("yes","y","1","true") else "0",
                    "REGEN_CHAPTERS":"1" if str(vals.get("regen_chapters","no")).lower() in ("yes","y","1","true") else "0",
                    "LLM_PROVIDER":str(vals.get("llm_provider") or os.environ.get("SYSTEM_BREAKERS_LLM_PROVIDER") or "lmstudio"),
                    "LLM_MODEL":str(vals.get("llm_model") or os.environ.get("SYSTEM_BREAKERS_LLM_MODEL") or "gemma-4-e4b-uncensored-hauhaucs-aggressive"),
                })
            if pipe != "crayon-lore":
                vals=WORKFLOWS.get(safe_id(data.get("workflow_id","")),{}).get("values",{})
                # The webapp only supplies configuration; each Python entry point remains authoritative.
                run_env.update({"WEB_RUN":"1","SKIP_RESUME_MENU":"1","WEB_BATCH_COUNT":"1","WEB_RESUME":"1" if vals.get("resume_from_task") else "0","WEB_RESUME_FROM_TASK":str(vals.get("resume_from_task","")),"WEB_RESUME_WORKFLOW_ID":str(vals.get("resume_workflow_id","")),"WEB_UPLOAD_TO_YOUTUBE":"1" if str(vals.get("upload_to_youtube","yes")).lower() in ("yes","y","1","true") else "0"})
                for key,value in vals.items():
                    if value is None: continue
                    env_key="WEB_"+re.sub(r"[^A-Z0-9_]","_",str(key).upper())
                    run_env[env_key]=json.dumps(value) if isinstance(value,(list,dict)) else str(value)
                run_env["STYLE"]=str(vals.get("style","arcane"))
                run_env["THUMBNAIL_BACKEND"]="codex"
                run_env["THUMBNAIL_MODEL"]="gpt-image-2"
                run_env["LLM_PROVIDER"]=str(vals.get("llm_provider") or os.environ.get("SYSTEM_BREAKERS_LLM_PROVIDER") or "lmstudio")
                run_env["LLM_MODEL"]=str(vals.get("llm_model") or os.environ.get("SYSTEM_BREAKERS_LLM_MODEL") or "gemma-4-e4b-uncensored-hauhaucs-aggressive")
                if pipe=="consciousness-protocol":
                    run_env["CP_SKIP_RESUME_MENU"]="1" if vals.get("resume_from_task") or vals.get("resume_disk_state") else "0"
                    run_env["CP_RESUME_REGEN_OPTIONS"]=json.dumps(vals.get("regen_options",{}))
                if vals.get("resume_disk_state"):
                    run_env["RESUME_STATE_FILE"]=str(vals.get("resume_disk_state"))
                    run_env.update({"WEB_RESOLUTION":str(vals.get("resolution","1440p")),"WEB_SOURCE_MODE":str(vals.get("source_mode","fictional")),"WEB_SOURCE_VALUE":str(vals.get("source_value",vals.get("topic",""))),"WEB_TOPIC":str(vals.get("topic",vals.get("source_value","")))})
                    m=re.search(r"ep(\d+)",str(vals.get("resume_disk_state")),re.I)
                    if m:
                        run_env["EPISODE_RESUME"]=str(int(m.group(1)))
                        run_env["WEB_EPISODE"]=str(int(m.group(1)))
                if pipe=="documentary-style":
                    run_env.update({"IMAGE_BACKEND":str(vals.get("image_backend","codex")),"IMAGE_MODEL":"gpt-image-2" if str(vals.get("image_backend","codex"))=="codex" else str(vals.get("image_model","")),"VIDEO_BACKEND":str(vals.get("video_backend","local")),"STYLE":str(vals.get("style","arcane")),"WEB_VIDEO_LENGTH":str(vals.get("video_length","25")),"WEB_TOPIC":str(vals.get("topic", "")),"WEB_SOURCE_VALUE":str(vals.get("source_value", "")),"WEB_SOURCE_URL":str(vals.get("source_url", "")),"WEB_SELECTED_IDEA":str(vals.get("selected_idea", "")),"WEB_SOURCE_MODE":str(vals.get("source_mode","rss")),"WEB_RENDER_SHORTS":"1" if str(vals.get("render_shorts","no")).lower() in ("yes","y","1","true") else "0","WEB_SHORT_COUNT":str(max(0,int(vals.get("short_count",3) or 3))),"WEB_SHORTS_CHILD_PIPELINE":"1","WEB_SHORTS_UPLOAD_BLOCKED_UNTIL_PARENT":"1"})
                elif pipe=="documentary-style-shorts":
                    run_env.update({"IMAGE_BACKEND":str(vals.get("image_backend","higgsfield")),"VIDEO_BACKEND":str(vals.get("video_backend","higgsfield")),"WEB_TOPIC":str(vals.get("topic", "") or vals.get("source_value", "")),"WEB_SOURCE_MODE":str(vals.get("source_mode","rss")),"WEB_SOURCE_VALUE":str(vals.get("source_value", "")),"WEB_SELECTED_IDEA":str(vals.get("selected_idea", "")),"WEB_DURATION":str(vals.get("duration","60")),"TARGET_SECONDS":str(vals.get("duration","60")),"SHORTS_FROM_EPISODE":"0","YOUTUBE_UPLOAD_ENABLED":"1" if str(vals.get("upload_to_youtube","no")).lower() in ("yes","y","1","true") else "0","WEB_RSS_FEEDS":json.dumps(vals.get("rss_feeds",[]))})
                elif pipe=="crayon-diet":
                    run_env.update({"WEB_SUBJECT":str(vals.get("subject", "")),"WEB_TOPIC":str(vals.get("topic") or vals.get("subject", "")),"WEB_SOURCE_MODE":str(vals.get("source_mode","rss")),"WEB_SELECTED_IDEA":str(vals.get("selected_idea", "")),"WEB_SOURCE_VALUE":str(vals.get("source_value", "")),"WEB_SOURCE_URL":str(vals.get("source_url", "")),"WEB_MODE":str(vals.get("mode", "debate")),"WEB_ROUNDS":str(vals.get("rounds","12")),"WEB_EPISODE":str(vals.get("episode_num", "1")),"WEB_UPLOAD":"1" if str(vals.get("upload_to_youtube","yes")).lower() in ("yes","y","1","true") else "0","WEB_RSS_FEEDS":json.dumps(vals.get("rss_feeds",[]))})
                elif pipe=="consciousness-protocol":
                    run_env.update({"WEB_QUESTION":str(vals.get("question", "")),"WEB_MUSIC_MODE":str(vals.get("music_mode","both")),"WEB_THEME":str(vals.get("terminal_theme","")),"CP_SERIES":str(vals.get("series", "sleep-meditation"))})
            # Final upload policy: apply after every pipeline-specific branch so
            # resume and fresh runs cannot accidentally re-enable YouTube upload.
            _upload_enabled = "1" if str(vals.get("upload_to_youtube", "yes")).lower() in ("yes", "y", "1", "true") else "0"
            run_env.update({"YOUTUBE_UPLOAD_ENABLED":_upload_enabled,"UPLOAD_TO_YOUTUBE":_upload_enabled,"WEB_UPLOAD_TO_YOUTUBE":_upload_enabled})
            if str(run_values.get("run_mode","production")).lower()=="sandbox":
                run_env.update({"SYSTEM_BREAKERS_SANDBOX":"1","WEB_SANDBOX":"1","YOUTUBE_UPLOAD_ENABLED":"0","UPLOAD_TO_YOUTUBE":"0","WEB_UPLOAD_TO_YOUTUBE":"0","DISCORD_ANNOUNCE":"0","DISCORD_ANNOUNCEMENT":"0"})
            review_file=resume_workflow.get("shot_review_file") if resume_workflow else ""
            if review_file and Path(review_file).is_file(): run_env["SYSTEM_BREAKERS_SHOT_REVIEW_FILE"]=str(review_file)
            proc_cmd=[pipeline_python(),str(cfg["script"])]
            if pipe=="consciousness-protocol":
                cp_idea_path=ROOT/"Guided Experiences"/"ideas"/f"web_{wid or uuid.uuid4().hex[:8]}.json"
                cp_idea_path.parent.mkdir(parents=True,exist_ok=True)
                selected=vals.get("selected_idea","")
                try: selected_obj=json.loads(selected) if isinstance(selected,str) and selected.startswith("{") else {}
                except Exception: selected_obj={}
                cp_idea={"title":str(vals.get("topic") or selected_obj.get("title") or "Untitled Guided Experiences Journey"),"idea":str(vals.get("topic") or selected_obj.get("title") or "Untitled Guided Experiences Journey"),"hook":selected_obj.get("hook",""),"series":str(selected_obj.get("series") or vals.get("series") or "sleep-meditation"),"target_minutes":int(vals.get("video_length",120) or 120),"direction":selected_obj.get("hook","")}
                cp_idea_path.write_text(json.dumps(cp_idea,indent=2),encoding="utf-8")
                proc_cmd += ["all","--idea",str(cp_idea_path),"--episode",str(vals.get("episode", "1")),"--minutes",str(vals.get("video_length",120)),"--music-mode",str(vals.get("music_mode", "both"))]
                if vals.get("terminal_theme"): proc_cmd += ["--theme",str(vals["terminal_theme"])]
            proc=subprocess.Popen(proc_cmd,cwd=str(cfg["script"].parent),env=run_env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0))
            PROCS[pipe]=proc.pid
            wid=safe_id(data.get("workflow_id")); w=workflow_state(wid) if wid else None
            if w:
                w.update({"stage":"running","progress":1,"pid":proc.pid,"started_at":now(),"python":pipeline_python(),"music_backend":"pixabay","pixabay_cache":str(ROOT/"pixabay music"),"upload_enabled":_upload_enabled == "1"}); w.setdefault("logs",[]).append({"time":now(),"message":f"{cfg['label']} pipeline started (PID {proc.pid}) using {pipeline_python()}."}); save_workflows()
                def _capture_pipeline_output():
                    try:
                        for line in proc.stdout:
                            msg=line.strip()
                            if not msg: continue
                            with LOCK:
                                ww=workflow_state(wid)
                                if ww:
                                    ww.setdefault("logs",[]).append({"time":now(),"message":msg})
                                    low=msg.lower()
                                    marker=re.match(r"\[TASK (START|DONE)\]\s+([a-z0-9-]+)", msg, re.I)
                                    if marker:
                                        action,key=marker.group(1).lower(),marker.group(2).lower()
                                        ww.setdefault("task_states",{})[key]={"status":"running" if action=="start" else "done","updated_at":now()}
                                        if action=="start":
                                            ww["current_task"]=key
                                            if key == "upload" and ww.get("stage")=="running":
                                                ww["stage"]="uploading"
                                                workflow_event(ww,"render_complete_upload_started")
                                            ranges=CP_TASK_RANGES if ww.get("pipeline")=="consciousness-protocol" else (SPLIT_TASK_RANGES if ww.get("pipeline")=="documentary-style" else (SHORTS_TASK_RANGES if ww.get("pipeline")=="documentary-style-shorts" else (CRAYON_TASK_RANGES if ww.get("pipeline")=="crayon-diet" else LORE_TASK_RANGES)))
                                            if key.startswith("round-"):
                                                try:
                                                    n=int(key.split("-",1)[1]); total=max(1,int((ww.get("values") or {}).get("rounds",1))); lo=round((n-1)/total*45)
                                                except Exception: lo=1
                                                ww["progress"]=max(1,min(99,lo))
                                            else:
                                                ww["progress"]=max(1,min(99,ranges.get(key,(1,99))[0]))
                                        else:
                                            ranges=CP_TASK_RANGES if ww.get("pipeline")=="consciousness-protocol" else (SPLIT_TASK_RANGES if ww.get("pipeline")=="documentary-style" else (SHORTS_TASK_RANGES if ww.get("pipeline")=="documentary-style-shorts" else (CRAYON_TASK_RANGES if ww.get("pipeline")=="crayon-diet" else LORE_TASK_RANGES)))
                                            if key.startswith("round-"):
                                                try:
                                                    n=int(key.split("-",1)[1]); total=max(1,int((ww.get("values") or {}).get("rounds",1))); hi=round(n/total*45)
                                                except Exception: hi=45
                                            else: hi=ranges.get(key,(1,99))[1]
                                            ww["progress"]=max(1,min(99,hi))
                                    elif ww.get("current_task"):
                                        ranges=CP_TASK_RANGES if ww.get("pipeline")=="consciousness-protocol" else (SPLIT_TASK_RANGES if ww.get("pipeline")=="documentary-style" else (SHORTS_TASK_RANGES if ww.get("pipeline")=="documentary-style-shorts" else (CRAYON_TASK_RANGES if ww.get("pipeline")=="crayon-diet" else LORE_TASK_RANGES)))
                                        lo,hi=ranges.get(ww["current_task"],(1,99)); ww["progress"]=min(hi,round(float(ww.get("progress",lo))+0.1,1))
                                    if low.startswith("[task data] upload="):
                                        try:
                                            payload=json.loads(msg.split("=",1)[1])
                                            ww["parent_video_id"]=payload.get("video_id","")
                                            ww["parent_video_url"]=payload.get("video_url","")
                                            ww.setdefault("task_outputs",{}).setdefault("upload",[]).append(payload)
                                        except Exception:
                                            pass
                                    if low.startswith("[task data] metadata "):
                                        md=ww.setdefault("metadata",{})
                                        mdata=re.match(r"\[TASK DATA\] metadata (titles|description|tags)=(.*)",msg,re.I)
                                        if mdata:
                                            try: md[{"titles":"titles","description":"description","tags":"tags"}[mdata.group(1).lower()]]=json.loads(mdata.group(2))
                                            except Exception: pass
                                    stages=[("metadata",("title","description","tags","chapter")),("story-bible",("story bible","character bible")),("hero-paragraphs",("hero paragraph","hero")),("paragraphs",("paragraph","narration")),("sentences",("sentence",)),("shot-list",("shot list","shot")),("scene-board",("scene board","scene card","board")),("tts",("tts","voice")),("images",("image","chapter card","portrait")),("image-regeneration",("regenerat",)),("parallax",("parallax",)),("music",("music",)),("video-pass-1",("video pass one",)),("video-pass-2",("video pass two",)),("render",("render",)),("upload",("upload",)),("discord-announcement",("discord","announcement"))]
                                    # Ordinary planning/establishing logs do not
                                    # advance tasks. Only explicit TASK markers
                                    # are authoritative for the UI.
                                    if marker:
                                        hits=[]
                                    elif ww.get("pipeline")=="documentary-style":
                                        # Documentary Style emits explicit markers; never infer
                                        # task state from arbitrary log text.
                                        hits=[]
                                    else:
                                        hits=[]
                                    if hits:
                                        hit=hits[-1]; ww.setdefault("task_timing",{}); key=stages[hit][0]; now_iso=now()
                                        for old in list(ww["task_timing"]):
                                            if old!=key and "completed_at" not in ww["task_timing"][old]:
                                                ww["task_timing"][old]["completed_at"]=now_iso
                                                a=datetime.fromisoformat(ww["task_timing"][old].get("started_at",now_iso).replace("Z","+00:00")); b=datetime.fromisoformat(now_iso.replace("Z","+00:00"))
                                                ww["task_timing"][old]["elapsed_seconds"]=max(0,(b-a).total_seconds())
                                        ww["task_timing"].setdefault(key,{"started_at":now_iso}); ww["task_timing"][key]["last_seen_at"]=now_iso
                                        ww["current_task"]=key; ww["progress"]=max(1,min(99,int((hit+1)*100/len(stages)))); ww.setdefault("task_outputs",{}).setdefault(key,[]).append(msg)
                                    save_workflows()
                    except Exception as exc:
                        notification_log("pipeline_output_capture_failed",pipeline=pipe,status=type(exc).__name__)
                    with LOCK:
                        rc=proc.wait()
                        ww=workflow_state(wid)
                        if ww:
                            rc=proc.poll(); finish=now()
                            artifact=workflow_artifact(ww) if rc==0 else ""
                            ww["artifact_path"]=artifact
                            verified=(rc==0 and bool(artifact))
                            ww["stage"]="complete" if verified else "failed"
                            ww["progress"]=100 if verified else min(99,ww.get("progress",1))
                            key=ww.get("current_task"); rec=ww.get("task_timing",{}).get(key) if key else None
                            if rec and "completed_at" not in rec:
                                rec["completed_at"]=finish
                                try: rec["elapsed_seconds"]=max(0,(datetime.fromisoformat(finish.replace("Z","+00:00"))-datetime.fromisoformat(rec.get("started_at",finish).replace("Z","+00:00"))).total_seconds())
                                except Exception: pass
                            if rc!=0:
                                msg=f"Pipeline exited with code {rc}."
                                ww["error"]=f"process_exit_{rc}"
                            elif not artifact:
                                msg="Pipeline exited with code 0, but no valid rendered MP4 was found; marked failed instead of complete."
                                ww["error"]="output_artifact_missing"
                            else:
                                # Metadata is created early, but chapter timing is
                                # authoritative only after final TTS/render output.
                                # Run the second metadata task for every pipeline
                                # before marking the workflow complete.
                                final_chapter_ok = False
                                try:
                                    artifact_path = Path(artifact).resolve()
                                    ep_dir = next(
                                        (p for p in [artifact_path, *artifact_path.parents]
                                         if p.parent.name.lower() == "episodes" and re.match(r"^ep\d+$", p.name, re.I)),
                                        None,
                                    )
                                    if ep_dir is None:
                                        raise RuntimeError("rendered episode directory not found")
                                    ww.setdefault("task_states",{})["final-chapters"]={"status":"running","updated_at":now()}
                                    ww["current_task"]="final-chapters"
                                    ww["progress"]=94 if pipe in ("documentary-style","documentary-style-shorts") else 98
                                    save_workflows()
                                    source = update_final_chapters(ep_dir, artifact)
                                    ww.setdefault("task_states",{})["final-chapters"]={"status":"done","updated_at":now()}
                                    ww.setdefault("task_outputs",{}).setdefault("final-chapters",[]).append(f"Updated description from final chapter source: {source}")
                                    final_chapter_ok = True
                                except Exception as exc:
                                    ww.setdefault("task_states",{})["final-chapters"]={"status":"failed","updated_at":now(),"error":str(exc)}
                                    ww["error"]="final_chapters_failed"
                                    ww.setdefault("logs",[]).append({"time":now(),"message":f"Final chapter update failed: {exc}"})
                                msg=(f"Pipeline completed and output artifact verified: {artifact}"
                                     + ("; final chapters updated from rendered timing." if final_chapter_ok else "; final chapters NOT updated."))
                            ww.setdefault("logs",[]).append({"time":finish,"message":msg})
                            if verified and pipe=="documentary-style" and ww.get("parent_video_url"):
                                _launch_linked_shorts(wid,ww)
                            save_workflows()
                threading.Thread(target=_capture_pipeline_output,daemon=True).start()
            return json_response(self,202,{"ok":True,"pipeline":pipe,"pid":proc.pid,"status":"started","workflow_id":wid,"resume_contract":"manifest-reconcile"})
        if u.path=="/api/schedule":
            try:
                job=local_schedule({**data,"id":safe_id(data.get("id")) or uuid.uuid4().hex[:12],"updated_at":now()})
                jobs=[j for j in scheduled_jobs() if j.get("id")!=job["id"]]; jobs.append(job); save_scheduled_jobs(jobs)
                return json_response(self,200,{"ok":True,"job":job})
            except ValueError as exc:return json_response(self,400,{"error":str(exc)})
        if u.path.startswith("/api/schedule/") and u.path.endswith("/delete"):
            ident=safe_id(u.path.split("/")[-2]); save_scheduled_jobs([j for j in scheduled_jobs() if j.get("id")!=ident]); return json_response(self,200,{"ok":True})
        return json_response(self,404,{"error":"not_found"})

def _launch_linked_shorts(parent_wid, parent):
    """Launch the real Shorts pipeline only after parent upload is verified."""
    vals=parent.get("values") or {}
    url=parent.get("parent_video_url") or ""
    if str(vals.get("render_shorts","no")).lower() not in ("yes","y","1","true"):
        return
    if not url:
        parent.setdefault("logs",[]).append({"time":now(),"message":"Shorts upload blocked: parent video URL is missing."})
        return
    cfg=PIPELINES.get("documentary-style-shorts")
    if not cfg or not cfg["script"].exists():
        parent.setdefault("logs",[]).append({"time":now(),"message":"Shorts child launch failed: real Shorts pipeline is unavailable."})
        return
    env=os.environ.copy()
    env.update({"WEB_RUN":"1","MUSIC_BACKEND":"pixabay","PIXABAY_MUSIC_CACHE":str(ROOT/"pixabay music"),"WEB_PARENT_WORKFLOW_ID":str(parent_wid),"WEB_PARENT_VIDEO_URL":url,"WEB_PARENT_VIDEO_ID":str(parent.get("parent_video_id", "")),"WEB_RELATED_VIDEO_URL":url,"WEB_SHORT_COUNT":str(max(0,int(vals.get("short_count",3) or 3))),"WEB_EPISODE":str(vals.get("episode_num", "")),"WEB_TOPIC":str(vals.get("topic", "")),"WEB_RSS_FEEDS":json.dumps(vals.get("rss_feeds",[])),"WEB_UPLOAD_TO_YOUTUBE":"1","YOUTUBE_UPLOAD_ENABLED":"1","SHORTS_FROM_EPISODE":"1","SHORTS_RELATED_VIDEO_URL":url})
    try:
        child_id=uuid.uuid4().hex
        child={"id":child_id,"pipeline":"documentary-style-shorts","parent_workflow_id":parent_wid,"parent_video_url":url,"parent_video_id":parent.get("parent_video_id",""),"values":{**vals,"parent_video_url":url,"upload_to_youtube":"yes"},"stage":"starting","progress":0,"logs":[{"time":now(),"message":"Linked Shorts child started after parent upload."}],"created_at":now()}
        with LOCK: WORKFLOWS[child_id]=child; save_workflows()
        proc=subprocess.Popen([pipeline_python(),str(cfg["script"])],cwd=str(cfg["script"].parent),env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0))
        child["pid"]=proc.pid; child["started_at"]=now(); child["python"]=pipeline_python(); PROCS[child_id]=proc.pid; child["stage"]="running"; save_workflows()
        def capture():
            try:
                for line in proc.stdout:
                    msg=line.strip()
                    if msg:
                        with LOCK:
                            child.setdefault("logs",[]).append({"time":now(),"message":msg})
                            m=re.search(r"(?:short|clip)[ _-]?(\d+)\s*(?:/|of)\s*(\d+)",msg,re.I)
                            if m and parent.get("short_tasks"):
                                idx=int(m.group(1))-1
                                if 0<=idx<len(parent["short_tasks"]): parent["short_tasks"][idx].update({"status":"running","preview":msg})
                            child["progress"]=min(99,child.get("progress",0)+0.1)
                            save_workflows()
                            parent_id=child.get("parent_workflow_id")
                            if parent_id in WORKFLOWS: WORKFLOWS[parent_id]["short_tasks"]=parent.get("short_tasks",[]); save_workflows()
            finally:
                rc=proc.wait()
                with LOCK:
                    child_artifact=workflow_artifact(child) if rc==0 else ""
                    child["artifact_path"]=child_artifact
                    child["stage"]="complete" if rc==0 and child_artifact else "failed"
                    child["progress"]=100 if rc==0 and child_artifact else child.get("progress",0)
                    if rc!=0:
                        child["error"]=f"process_exit_{rc}"
                        msg=f"Shorts child exited with code {rc}."
                    elif not child_artifact:
                        child["error"]="output_artifact_missing"
                        msg="Shorts child exited with code 0, but no valid rendered MP4 was found."
                    else:
                        msg=f"Shorts child completed and output artifact verified: {child_artifact}"
                    child.setdefault("logs",[]).append({"time":now(),"message":msg})
                    if parent.get("short_tasks"):
                        for st in parent["short_tasks"]: st["status"]="done" if child["stage"]=="complete" else "failed"; st["preview"]=msg
                    save_workflows()
                    parent_id=child.get("parent_workflow_id")
                    if parent_id in WORKFLOWS: WORKFLOWS[parent_id]["short_tasks"]=parent.get("short_tasks",[]); save_workflows()
        threading.Thread(target=capture,daemon=True).start()
        parent["shorts_workflow_id"]=child_id
        count=max(0,int(vals.get("short_count",3) or 3))
        parent["short_tasks"]=[{"id":f"short-{i}","label":f"Short {i}/{count}","status":"pending","preview":None} for i in range(1,count+1)]
        parent.setdefault("logs",[]).append({"time":now(),"message":f"Linked Shorts workflow launched: {child_id} ({count} Shorts)."})
    except Exception as exc:
        parent.setdefault("logs",[]).append({"time":now(),"message":f"Linked Shorts launch failed: {type(exc).__name__}"})

def auto_ping_channels():
    for channel in CHANNELS:
        try:
            result=auth_call(channel,"verify"); state=update_auth_state(channel,result)
            if state["status"]!="connected":
                notification_log("youtube_auth_failed",channel=channel,status=state.get('error','re-auth required'))
                print(f"[YOUTUBE AUTH FAILED] {CHANNELS[channel]['label']}: {state.get('error','re-auth required')}",flush=True)
        except Exception as exc:
            state=update_auth_state(channel,{"ok":False,"status":type(exc).__name__}); notification_log("youtube_auth_failed",channel=channel,status=type(exc).__name__); print(f"[YOUTUBE AUTH FAILED] {CHANNELS[channel]['label']}: {type(exc).__name__}",flush=True)

def launch_scheduled_job(job):
    pipe=safe_id(job.get("pipeline","")); cfg=PIPELINES.get(pipe)
    if not cfg or not cfg["script"].exists(): return False
    if auth_state(cfg["channel"]).get("status") != "connected":
        try:
            result=auth_call(cfg["channel"],"verify"); update_auth_state(cfg["channel"],result)
            if not result.get("ok"): return False
        except Exception: return False
    env=os.environ.copy(); env.update({"WEB_RUN":"1","MUSIC_BACKEND":"pixabay","PIXABAY_MUSIC_CACHE":str(ROOT/"pixabay music"),"SKIP_RESUME_MENU":"1","SCHEDULED_UPLOAD":"1","SCHEDULE_ID":str(job.get("id","")),"LLM_PROVIDER":os.environ.get("SYSTEM_BREAKERS_LLM_PROVIDER","lmstudio"),"LLM_MODEL":os.environ.get("SYSTEM_BREAKERS_LLM_MODEL","gemma-4-e4b-uncensored-hauhaucs-aggressive")})
    vals=job.get("values") or {}
    for k,v in vals.items(): env["WEB_"+str(k).upper()]=str(v)
    cmd=[pipeline_python(),str(cfg["script"])]
    if pipe=="consciousness-protocol": cmd += ["all","--episode",str(vals.get("episode","1"))]
    proc=subprocess.Popen(cmd,cwd=str(cfg["script"].parent),env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0))
    PROCS[pipe]=proc.pid
    job["workflow_id"] = job.get("workflow_id") or uuid.uuid4().hex
    wf={"id":job["workflow_id"],"pipeline":pipe,"values":vals,"stage":"running","progress":1,"logs":[],"schedule_id":job.get("id"),"created_at":now(),"pid":proc.pid}
    with LOCK: WORKFLOWS[wf["id"]]=wf; save_workflows()
    def capture_scheduled():
        for line in proc.stdout:
            msg=line.strip()
            if msg:
                with LOCK:
                    wf["logs"].append({"time":now(),"message":msg}); wf["progress"]=min(99,wf["progress"]+0.1); save_workflows()
        rc=proc.wait()
        with LOCK:
            wf["stage"]="complete" if rc==0 else "failed"; wf["progress"]=100 if rc==0 else wf["progress"]; wf["error"]="process_exit_%s"%rc if rc else ""; save_workflows()
            jobs=scheduled_jobs()
            for j in jobs:
                if j.get("id")==job.get("id"): j.update({"state":"complete" if rc==0 else "failed","finished_at":now(),"workflow_id":wf["id"],"last_error":wf.get("error","")})
            save_scheduled_jobs(jobs)
    threading.Thread(target=capture_scheduled,daemon=True).start()
    job["workflow_id"]=wf["id"]
    return proc.pid

def generation_active(exclude=""):
    return any(w.get("id")!=exclude and w.get("stage") in ("running","waiting","rendering") for w in WORKFLOWS.values())

def generation_queue_loop():
    """Single FIFO generation slot. Uploading is not represented as a generation slot."""
    while True:
        try:
            with LOCK:
                queued=sorted((w for w in WORKFLOWS.values() if w.get("stage")=="queued"),key=lambda w:w.get("queued_at",w.get("created_at","")))
                active=generation_active()
            if queued and not active:
                w=queued[0]; w["stage"]="waiting"; w.setdefault("logs",[]).append({"time":now(),"message":"Generation queue slot acquired; starting pipeline."}); save_workflows()
                try:
                    req=urllib.request.Request(f"http://{HOST}:{PORT}/api/run",data=json.dumps({"pipeline":w.get("pipeline"),"workflow_id":w.get("id"),"auth_preflight":True,"values":w.get("values") or {}}).encode(),headers={"Content-Type":"application/json"},method="POST")
                    urllib.request.urlopen(req,timeout=20).read()
                except Exception as exc:
                    w["stage"]="failed"; w["error"]=f"queue_start_failed:{type(exc).__name__}"; w.setdefault("logs",[]).append({"time":now(),"message":f"Queue start failed: {exc}"}); save_workflows()
        except Exception as exc: print(f"[QUEUE] {type(exc).__name__}: {exc}",flush=True)
        time.sleep(2)

def scheduler_loop():
    reconcile_scheduled_jobs()
    while True:
        try:
            jobs=reconcile_scheduled_jobs(); changed=False; now_dt=datetime.now(MELBOURNE)
            for job in jobs:
                if job.get("state") != "scheduled": continue
                try: due=datetime.fromisoformat(str(job["local_datetime"]).replace("Z","+00:00")).astimezone(MELBOURNE)
                except Exception: continue
                if due <= now_dt:
                    pid=launch_scheduled_job(job)
                    if pid:
                        job.update({"state":"running","pid":pid,"started_at":now(),"attempt_count":int(job.get("attempt_count",0))+1,"last_error":""})
                    else:
                        job.update({"state":"scheduled","last_error":"YouTube authorization unavailable; retrying"})
                    changed=True
            if changed: save_scheduled_jobs(jobs)
        except Exception as exc: print(f"[SCHEDULER] {type(exc).__name__}: {exc}",flush=True)
        time.sleep(15)

def main():
    os.chdir(ROOT)
    reconcile_workflows()
    threading.Thread(target=auto_ping_channels,daemon=True).start()
    threading.Thread(target=scheduler_loop,daemon=True).start()
    threading.Thread(target=generation_queue_loop,daemon=True).start()
    print(f"AI Video Studio control app: http://{HOST}:{PORT}/system_breakers.html",flush=True)
    ThreadingHTTPServer((HOST,PORT),Handler).serve_forever()
if __name__=="__main__":main()

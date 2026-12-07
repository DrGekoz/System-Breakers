#!/usr/bin/env python3
"""Local System Breakers control plane.
Stdlib-only HTTP server for the companion web UI. No secrets are returned.
"""
from __future__ import annotations
import base64, copy, json, os, re, shutil, subprocess, sys, threading, time, hashlib, uuid, urllib.parse, urllib.request, xml.etree.ElementTree as ET, calendar
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from asset_manifest import reconcile, record_rejection, event as manifest_event, validate_image
from review_gate import review_deadline, review_timeout_seconds
from local_llm import is_bonsai as _local_llm_is_bonsai, text as _local_llm_text
try:
    from shot_review import review_shot_id
except Exception:
    def review_shot_id(shot, index=0):
        return str(shot.get("id") or shot.get("shot_id") or f"shot-{index + 1}")

ROOT = Path(__file__).resolve().parent
# Local text inference is the ONE Gemma 4 uncensored llama.cpp server (gemma_cpp.py, :8083).
# LM Studio is retired (Joe, 2026-12-05); nothing listens on :1234 any more.
_LOCAL_MODEL_ALIAS = "gemma4-uncensored-drs"
_LOCAL_CHAT_URL = "http://127.0.0.1:8083/v1/chat/completions"
_LOCAL_MODELS_URL = "http://127.0.0.1:8083/v1/models"
_LOCAL_PORT = 8083
try:  # pragma: no cover - the server module lives beside this file
    import gemma_cpp as _gemma_cpp
    _LOCAL_CHAT_URL = _gemma_cpp.CHAT_URL
    _LOCAL_MODELS_URL = _gemma_cpp.MODELS_URL
    _LOCAL_MODEL_ALIAS = _gemma_cpp.ALIAS
    _LOCAL_PORT = _gemma_cpp.PORT
except Exception:  # noqa: BLE001
    _gemma_cpp = None
# Persistent per-channel YouTube auth status used by the control plane.
AUTH_STATE_PATH = Path.home() / ".system-breakers-youtube-auth.json"
DASHBOARD_CACHE_PATH = ROOT / ".system-breakers-dashboard-cache.json"
SETTINGS_PATH = Path.home() / ".system-breakers-settings.json"
DEFAULT_SETTINGS = {"theme":"cyan","llm_provider":"local","llm_models":{"codex":"gpt-5.6-luna","bonsai":"bonsai-27b-q1_0","local":"gemma4-uncensored-drs"}}
def load_settings():
    try:
        value=json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        out={**DEFAULT_SETTINGS, **value}
        out["llm_models"]={**DEFAULT_SETTINGS["llm_models"], **(value.get("llm_models") or {})}
        return out
    except Exception:
        return dict(DEFAULT_SETTINGS)
def save_settings(value):
    merged={**DEFAULT_SETTINGS, **(value or {})}
    _prov=str(merged.get("llm_provider")).lower()
    # "lmstudio" is accepted as a legacy name for the local Gemma cpp server.
    merged["llm_provider"]=("codex" if _prov=="codex" else
                            ("bonsai" if _prov=="bonsai" else "local"))
    merged["llm_models"]={**DEFAULT_SETTINGS["llm_models"], **(merged.get("llm_models") or {})}
    SETTINGS_PATH.write_text(json.dumps(merged,indent=2),encoding="utf-8")
    return merged
CP_SERIES = {}
try:
    import importlib.util
    _cp_spec=importlib.util.spec_from_file_location("cp_pipeline_series",ROOT/"Consciousness Protocol"/"consciousness_protocol.py")
    _cp_mod=importlib.util.module_from_spec(_cp_spec); _cp_spec.loader.exec_module(_cp_mod)
    CP_SERIES=_cp_mod.SERIES
except Exception:
    CP_SERIES={}

DSSC_TITLE_RESEARCH = None
try:
    _dssc_research_spec=importlib.util.spec_from_file_location(
        "dssc_title_research", ROOT / "Deep Space Social Club" / "dssc_title_research.py"
    )
    DSSC_TITLE_RESEARCH=importlib.util.module_from_spec(_dssc_research_spec)
    _dssc_research_spec.loader.exec_module(DSSC_TITLE_RESEARCH)
except Exception:
    DSSC_TITLE_RESEARCH=None
HOST, PORT = "127.0.0.1", 8773
MAX_LOG = 400
LORE_TASK_RANGES = {"metadata":(0,1),"story-bible":(0,1),"hero-paragraphs":(0,2),"paragraphs":(0,3),"sentences":(0,4),"shot-list":(0,5),"scene-board":(0,5),"tts":(5,25),"images":(25,50),"image-regeneration":(25,50),"parallax":(50,75),"music":(75,76),"video-pass-1":(76,87),"video-pass-2":(87,98),"render":(76,98),"final-chapters":(98,99),"upload":(99,99.5),"discord-announcement":(99.5,100)}
CP_TASK_RANGES={"idea":(0,1),"framework":(1,8),"paragraph-ideas":(8,15),"manuscript":(15,35),"tts":(35,55),"whisper":(55,60),"music":(60,70),"terminal":(70,78),"visuals":(70,78),"render":(78,97),"final-chapters":(97,99),"verify":(98,99),"upload":(99,100)}
CRAYON_TASK_RANGES = {"rounds":(1,55),"final-production":(55,95),"final-chapters":(95,99)}
CRAYON_TASKS = {"rounds":"Debate rounds","final-production":"Final production","final-chapters":"Final video chapter markers"}
SPLIT_TASK_RANGES = {"metadata":(0,5),"story-bible":(5,12),"paragraphs":(12,25),"shot-list":(25,38),"scene-board":(38,45),"tts":(45,58),"images":(58,72),"parallax":(72,82),"music":(82,87),"render":(87,94),"final-chapters":(94,97),"upload":(97,99),"discord-announcement":(99,100)}
SHORTS_TASK_RANGES = {"source":(1,10),"script":(10,25),"images":(25,50),"tts":(25,55),"render":(55,94),"final-chapters":(94,97),"upload":(97,100)}
DSS_TASK_RANGES = {"planning":(0,8),"aria-generation":(8,58),"mastering":(58,63),"mix":(63,70),"review":(70,74),"image":(74,80),"vj":(80,84),"render":(84,93),"metadata":(93,96),"verify":(96,98),"captions":(98,99),"upload":(99,100),"discord-announcement":(100,100)}
def _task_keys(pipe):
    if pipe == "deep-space-social-club":
        return list(DSS_TASK_RANGES.keys())
    if pipe == "consciousness-protocol":
        return list(CP_TASK_RANGES.keys())
    if pipe == "split-node":
        return list(SPLIT_TASK_RANGES.keys())
    if pipe == "split-node-shorts":
        return list(SHORTS_TASK_RANGES.keys())
    if pipe == "crayon-diet":
        return list(CRAYON_TASK_RANGES.keys())
    return list(LORE_TASK_RANGES.keys())

def _initial_task_states(pipe):
    return {k:{"status":"pending"} for k in _task_keys(pipe)}

WORKFLOWS = {}
ASSET_GENERATIONS = {}
REVIEW_PIPELINES = {"split-node", "crayon-lore"}
REVIEW_TIMEOUT_SECONDS = review_timeout_seconds()


def _new_review_gate():
    return {
        "type": "image-refs",
        "status": "waiting",
        "created_at": now(),
        "deadline": review_deadline(),
        "timeout_seconds": REVIEW_TIMEOUT_SECONDS,
        "unlimited": False,
    }


REVIEW_PREPARATIONS = {}
REVIEW_PREP_LOCK = threading.RLock()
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
    CP_THEME_OPTIONS = list(json.loads((ROOT / "Consciousness Protocol" / "terminal_themes.json").read_text(encoding="utf-8")).keys())
except Exception:
    CP_THEME_OPTIONS = ["green"]
SETUP_SCHEMAS = {
    "split-node": {"label":"Split Node","questions":[
        {"id":"topic","label":"Topic / angle (or leave blank for idea generation)","type":"text","default":"","required":False},
        {"id":"video_length","label":"Video length (minutes)","type":"number","default":1,"required":True},
        {"id":"source_mode","label":"Source mode","type":"select","default":"rss","options":["rss","manual","url","fictional"]},
        {"id":"source_value","label":"Manual topic, URL, or selected idea","type":"textarea","default":"","required":False},
        {"id":"idea_count","label":"Ideas to generate","type":"number","default":1},
        {"id":"resolution","label":"Resolution","type":"select","default":"1440p","options":["1080p","1440p","4k"]},
        {"id":"style","label":"Visual style","type":"select","default":"arcane","options":["arcane","bold-outline","noir","synthwave"]},
        {"id":"image_backend","label":"Image backend","type":"select","default":"codex","options":["codex","local","fal","runpod"]},
        {"id":"video_backend","label":"Video backend","type":"select","default":"local","options":["local","fal","runpod"]},
        {"id":"render_shorts","label":"Render Shorts after full video","type":"select","default":"no","options":["yes","no"]},
        {"id":"short_count","label":"Number of Shorts","type":"number","default":3}
    ]},
    "split-node-shorts": {"label":"Split Node Shorts","questions":[
        {"id":"source_mode","label":"Source mode","type":"select","default":"rss","options":["rss","manual","url","fictional"]},
        {"id":"source_value","label":"Manual topic, URL, or selected idea","type":"textarea","default":"","required":False},
        {"id":"idea_count","label":"Ideas to generate","type":"number","default":1},
        {"id":"duration","label":"Duration (seconds)","type":"number","default":60},
        {"id":"image_backend","label":"Image backend","type":"select","default":"higgsfield","options":["higgsfield","codex","local"]},
        {"id":"video_backend","label":"Motion backend","type":"select","default":"higgsfield","options":["higgsfield","none"]}
    ]},
    "crayon-diet": {"label":"Crayon Diet","questions":[
        {"id":"upload_to_youtube","label":"Upload to YouTube?","type":"select","default":"yes","options":["yes","no"]},
        {"id":"mode","label":"Debate mode","type":"select","default":"debate","options":["debate","podcast","council"]},
        {"id":"video_length","label":"Video length (minutes)","type":"number","default":1,"required":True},
        {"id":"run_mode","label":"Run mode","type":"select","default":"production","options":["sandbox","production"]},
        {"id":"rounds","label":"Debate rounds","type":"number","default":12},
        {"id":"source_mode","label":"Source mode","type":"select","default":"rss","options":["rss","manual","url","fictional"]},
        {"id":"source_value","label":"Manual topic, URL, or selected idea","type":"textarea","default":"","required":False},
        {"id":"idea_count","label":"Ideas to generate","type":"number","default":1},
        {"id":"audience","label":"Audience","type":"text","default":"curious adults"},
        {"id":"render_shorts","label":"Render Shorts","type":"select","default":"no","options":["yes","no"]}
    ]},
    "crayon-lore": {"label":"Crayon Lore", "questions":[
        {"id":"episode_num","label":"Episode number","type":"number","default":1,"required":True},
        {"id":"video_length","label":"Video length (minutes)","type":"number","default":1,"required":True},
        {"id":"run_mode","label":"Run mode","type":"select","default":"production","options":["sandbox","production"]},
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
        {"id":"rewrite_lore","label":"Re-write this using LLM?","type":"select","default":"yes","options":["yes","no"]},
        {"id":"easter_egg","label":"Hide an easter egg in one shot?","type":"select","default":"yes","options":["yes","no"]},
                {"id":"easter_egg_name","label":"Easter egg","type":"select","default":"duck pope","options":["duck pope"]},
                {"id":"easter_egg_prompt","label":"Easter egg name + prompt (Edit)","type":"textarea","default":"duck pope: In the far background, very small and soft-focus, is the Duck Pope - an ancient majestic sacred tiny white duck dressed as a pope, wearing a tall two-peaked white-and-gold papal mitre and a small white papal robe with gold trim. He is tiny and barely noticeable in the distance, blurred, not the subject of the shot, a subtle hidden detail."},
    ]},
    "deep-space-social-club": {"label":"Deep Space Social Club","questions":[
        {"id":"title","label":"Set title or angle (used as the idea-generation seed)","type":"text","default":"Neon Pilgrimage: Psychedelic Progressive House"},
        {"id":"idea_count","label":"Ideas to generate","type":"number","default":6},
        {"id":"video_length","label":"Set length (minutes, custom)","type":"number","default":30,"required":True},
        {"id":"mastering_reference","label":"Mastering reference","type":"text","default":"mastering_ref/5107882_Four Twenty_Original Mix.wav"},
        {"id":"music_generation_model","label":"Music Generation Model","type":"select","default":"suno-v4.5all","options":["suno-v4.5all","suno-v5","aria-legacy"]},
        {"id":"use_rack4master","label":"Use Rack4master to master tracks?","type":"select","default":"no","options":["yes","no"]},
        {"id":"vj_query","label":"Pixabay VJ search terms","type":"text","default":"vj loop"},
        {"id":"mixing_style","label":"Mixing style","type":"select","default":"ffmpeg-crossfade","options":["ffmpeg-crossfade","ai-mixing"]},
        {"id":"hero_style","label":"Hero visual style","type":"select","default":"retro-ps2","options":["retro-ps2"]},
        {"id":"hero_path","label":"Existing hero image path (optional)","type":"text","default":""},
        {"id":"upload_to_youtube","label":"Upload to YouTube?","type":"select","default":"yes","options":["yes","no"]}
    ]},
    "consciousness-protocol": {"label":"Consciousness Protocol","questions":[
        {"id":"terminal_theme","label":"Terminal visual theme","type":"select","default":"green","options":CP_THEME_OPTIONS},
        {"id":"video_length","label":"Video length (minutes)","type":"number","default":1,"required":True},
        {"id":"idea_count","label":"Ideas to generate","type":"number","default":1},
        {"id":"upload_to_youtube","label":"Upload to YouTube?","type":"select","default":"yes","options":["yes","no"]}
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
    if "run_mode" not in _ids:
        _schema["questions"].append({"id":"run_mode","label":"Run mode","type":"select","default":"production","options":["sandbox","production"]})
    else:
        for _q in _schema["questions"]:
            if _q.get("id")=="run_mode": _q.update({"label":"Run mode","default":"production","options":["sandbox","production"]})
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
    if lines and re.match(r"^\s*\[Crayon Lore #", lines[0], re.I):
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
    """Persist a consistent workflow snapshot atomically."""
    # Capture under the same lock used by workflow_state/mutations. Dumping
    # the live dict outside the lock races capture threads and raises
    # ``dictionary changed size during iteration``.
    with LOCK:
        snapshot=copy.deepcopy(WORKFLOWS)
    payload=json.dumps(snapshot, indent=2, ensure_ascii=False)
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
# A control-plane restart must never lose an in-flight workflow. The worker is
# resumed explicitly by the user, so recover non-terminal states as paused.
for _w in WORKFLOWS.values():
    if _w.get("stage") in ("running", "rendering", "uploading", "waiting"):
        _w["stage"]="paused"; _w["recovery_reason"]="control_server_restart"; _w["paused_at"]=datetime.now(timezone.utc).isoformat()
        _w.setdefault("logs",[]).append({"time":datetime.now(timezone.utc).isoformat(),"message":"Recovered after control-server restart. Paused safely; press Resume to continue."})
try: save_workflows()
except Exception: pass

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
    "split-node": {"label":"Split Node", "pipelines":["split-node","split-node-shorts"]},
    "crayon-diet": {"label":"Crayon Diet", "pipelines":["crayon-diet","crayon-lore"]},
    "consciousness-protocol": {"label":"Consciousness Protocol", "pipelines":["consciousness-protocol"]},
    "deep-space-social-club": {"label":"Deep Space Social Club", "pipelines":["deep-space-social-club"]},
}
PIPELINES = {
    "split-node": {"label":"Split Node", "accent":"#ef4444", "script":ROOT/"system_breakers.py", "channel":"split-node"},
    "split-node-shorts": {"label":"Split Node Shorts", "accent":"#991b1b", "script":ROOT/"Shorts"/"split_node_shorts.py", "channel":"split-node"},
    "crayon-diet": {"label":"Crayon Diet", "accent":"#facc15", "script":ROOT/"Crayon Diet"/"crayon_diet.py", "channel":"crayon-diet"},
    "crayon-lore": {"label":"Crayon Lore", "accent":"#22c55e", "script":ROOT/"Crayon Lore"/"crayon_lore.py", "channel":"crayon-diet"},
    "consciousness-protocol": {"label":"Consciousness Protocol", "accent":"#8b5cf6", "script":ROOT/"Consciousness Protocol"/"consciousness_protocol.py", "channel":"consciousness-protocol"},
    "deep-space-social-club": {"label":"Deep Space Social Club", "accent":"#22d3ee", "script":ROOT/"Deep Space Social Club"/"dss_build.py", "channel":"deep-space-social-club"},
}
PIPELINES["split-node"]["root"] = ROOT / "Split Node"
PIPELINES["split-node-shorts"]["root"] = ROOT / "Shorts"
PIPELINES["crayon-diet"]["root"] = ROOT / "Crayon Diet"
PIPELINES["crayon-lore"]["root"] = ROOT / "Crayon Lore"
PIPELINES["consciousness-protocol"]["root"] = ROOT / "Consciousness Protocol"
PIPELINES["deep-space-social-club"]["root"] = ROOT / "Deep Space Social Club"

def auth_module():
    import importlib.util
    spec=importlib.util.spec_from_file_location("youtube_reauth_control",ROOT/"youtube_reauth.py"); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); mod.CONTROL_PLANE_NONINTERACTIVE=True; return mod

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
        if pipe == "deep-space-social-club":
            title = str(values.get("title") or values.get("topic") or "").strip()
            if title:
                dslug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
                dslug = f"{dslug[:68].rstrip('-')}-{hashlib.sha1(title.encode('utf-8')).hexdigest()[:10]}"
                droot = base / "episodes" / dslug
                if droot.is_dir():
                    exact += [droot / "dssc_final.mp4", droot / "video" / "dssc_final.mp4"]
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
    vals = w.get("values") or {}
    if pipe == "deep-space-social-club":
        title = str(vals.get("title") or vals.get("topic") or "").strip()
        if title:
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
            slug = f"{slug[:68].rstrip('-')}-{hashlib.sha1(title.encode('utf-8')).hexdigest()[:10]}"
            for base in (Path(cfg.get("root", ROOT)), Path(cfg.get("root", ROOT))/"test_episodes"):
                candidate = base/"episodes"/slug if base.name != "test_episodes" else base/slug
                if candidate.is_dir(): return candidate
    root = Path(cfg.get("root", ROOT)) / "episodes"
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
    if raw not in (None, ""): return None
    if root.is_dir():
        eps = [p for p in root.glob("ep*") if p.is_dir()]
        if eps: return max(eps, key=lambda p: p.stat().st_mtime)
    return None

RESUME_ARTIFACT_PATTERNS={
    "metadata":["metadata/*.json","*metadata*.json"],
    "story-bible":["*story*bible*","*character*bible*"],
    "hero-paragraphs":["*hero*paragraph*"],
    "paragraphs":["*narration*","*paragraph*"],
    "sentences":["*sentence*"],
    "shot-list":["*shot*list*","*shot*json"],
    "scene-board":["*scene*board*","*storyboard*"],
    "tts":["*.wav","*.mp3","*.m4a","*.ogg"],
    "images":["*.png","*.jpg","*.jpeg","*.webp"],
    "image-regeneration":["*regenerat*"],
    "parallax":["*parallax*","*depth*","*motion*"],
    "chapter-cards":["*chapter*card*"],
    "chapter_card_parallax":["*chapter*parallax*"],
    "music":["*music*","*score*","*soundtrack*"],
    "video-pass-1":["*pass*1*","*video*pass*1*"],
    "video-pass-2":["*pass*2*","*video*pass*2*"],
    "render":["final*.mp4","*render*.mp4","video/*.mp4","*.mp4"],
    "final-production":["final*.mp4","*render*.mp4","video/*.mp4","*.mp4"],
    "upload":["*upload*","*youtube*"],
    "final-chapters":["*chapter*","*chapters*"]
}
def _infer_resume_task_states(w):
    """Merge persisted task state with evidence from the workflow's episode folder."""
    states=_initial_task_states(w.get("pipeline",""))
    for key,val in (w.get("task_states") or {}).items():
        states[key]=dict(val) if isinstance(val,dict) else {"status":str(val)}
    state_path=Path(str(w.get("resume_state") or (w.get("values") or {}).get("resume_disk_state") or ""))
    try:
        saved=json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
        if saved.get("bible") or saved.get("character_sheets"): states.setdefault("story-bible",{}).update({"status":"done","inferred":True,"artifact":"resume_state"})
        if saved.get("narration"): states.setdefault("paragraphs",{}).update({"status":"done","inferred":True,"artifact":"resume_state"})
        if saved.get("sentence_para_map"): states.setdefault("sentences",{}).update({"status":"done","inferred":True,"artifact":"resume_state"})
        if isinstance(saved.get("shots"),list) and saved.get("shots"): states.setdefault("shot-list",{}).update({"status":"done","inferred":True,"artifact":"resume_state"})
        if saved.get("shots") and all(isinstance(x,dict) and (x.get("scene") or x.get("prompt")) for x in saved["shots"]): states.setdefault("scene-board",{}).update({"status":"done","inferred":True,"artifact":"resume_state"})
    except (OSError,ValueError,TypeError): pass
    ep=workflow_episode_dir(w)

    if not ep or not ep.is_dir(): return states
    for key,pats in RESUME_ARTIFACT_PATTERNS.items():
        if states.get(key,{}).get("status")=="done": continue
        found=[]
        for pat in pats:
            try: found.extend(x for x in ep.rglob(pat) if x.is_file() and x.stat().st_size>1000)
            except OSError: pass
        # Do not infer the generic image task from unrelated metadata/audio files.
        if key=="images": found=[x for x in found if x.parent.name.lower() not in ("metadata","audio","music","tts")]
        if key in ("render","final-production") and found:
            found=[x for x in found if x.suffix.lower()==".mp4" and x.parent.name.lower() in ("video","render","output") or x.suffix.lower()==".mp4"]
        if found:
            states.setdefault(key,{}) .update({"status":"done","inferred":True,"artifact_count":len({str(x.resolve()) for x in found})})
    return states

def _resume_progress(pipe,states):
    keys=_task_keys(pipe); total=len(keys) or 1
    done=sum(1 for k in keys if (states.get(k) or {}).get("status")=="done")
    return done,total,round(done*100/total,1)

def workflow_preview_payload(w, task="", since=0):
    logs = list(w.get("logs") or [])
    try: since = max(0, int(since or 0))
    except (TypeError, ValueError): since = 0
    task = str(task or "")
    outputs = w.get("task_outputs") or {}
    text = outputs.get(task) or []
    if not isinstance(text, list): text = [text]
    # Never let heuristic task routing contaminate previews. Prefer explicit
    # task markers; otherwise retain only messages belonging to this task.
    terms={"tts":("tts","voice","audio","narration"),"shot-list":("shot list","shot-list","shot prompt"),"scene-board":("scene board","scene-board","scene card","storyboard","board")}
    if task in terms:
        filtered=[x for x in text if any(t in str(x).lower() for t in terms[task])]
        if filtered: text=filtered
    if not text and task not in terms:
        # Keep the right-hand preview task-specific. Capture only the log
        # segment belonging to the requested TASK START/DONE pair.
        started = False; scoped = []
        for rec in logs:
            msg = str(rec.get("message", ""))
            m = re.match(r"\[TASK (START|DONE)\]\s+([a-z0-9-]+)", msg, re.I)
            if m and m.group(2).lower() == task.lower():
                started = m.group(1).upper() == "START"
            if started: scoped.append(msg)
            if started and m and m.group(1).upper() == "DONE" and m.group(2).lower() == task.lower():
                break
        text = scoped or [f"No output recorded for task: {task}"]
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
        if not artifact and w.get("stage")=="paused":
            w["stage"]="paused"; w["error"]=""; msg="Paused worker ended before rendering an MP4; workflow remains resumable from saved state."
        else:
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
            if w.get("stage")=="paused":
                w["stage"]="paused"; w["error"]=""; w.setdefault("logs",[]).append({"time":now(),"message":"Paused workflow remains resumable after worker exit; use Resume to relaunch from saved state."}); changed=True; continue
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
    # Each pipeline is isolated. Crayon Lore is intentionally sourced only
    # from this exact directory, with no fallback to parent or other pipelines.
    roots=[
        ROOT,
        ROOT/"Split Node",
        ROOT/"Shorts",
        ROOT/"Crayon Diet",
        ROOT/"Crayon Lore",
        ROOT/"Consciousness Protocol",
        ROOT/"Deep Space Social Club"/"episodes",
        ROOT/"Deep Space Social Club"/"test_episodes",
    ]
    found=[]
    seen=set()
    for episode_root in roots:
        if not episode_root.is_dir():
            continue
        for p in episode_root.iterdir():
            if not p.is_dir() or p in seen: continue
            # Standard pipelines use ep###; DSSC uses title-slug directories
            # containing the canonical episode contract.
            if (re.fullmatch(r"ep\d+", p.name, re.I) or (p/"episode.json").is_file()):
                found.append(p); seen.add(p)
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

def _contract_file(ep, value, fallback=None):
    raw=str(value or fallback or '').strip()
    if not raw: return None
    p=Path(raw)
    return p if p.is_absolute() else Path(ep)/p

def _probe_av(path):
    p=Path(path) if path else None
    if not p or not p.is_file() or p.stat().st_size < 1000: return {'ok':False,'path':str(p or ''),'status':'missing'}
    try:
        r=subprocess.run(['ffprobe','-v','error','-show_entries','stream=codec_type,width,height,channels:format=duration','-of','json',str(p)],capture_output=True,text=True,timeout=20,check=True)
        data=json.loads(r.stdout or '{}'); streams=data.get('streams') or []; kinds={x.get('codec_type') for x in streams}; duration=float((data.get('format') or {}).get('duration') or 0)
        return {'ok':duration>0 and bool(kinds),'path':str(p),'duration':duration,'streams':streams,'kinds':sorted(kinds)}
    except Exception as exc: return {'ok':False,'path':str(p),'status':type(exc).__name__}

def _dssc_chapters_ok(rows,duration):
    if not isinstance(rows,list) or not rows or duration<=0:return False
    starts=[]
    for row in rows:
        if not isinstance(row,dict) or not row.get('timestamp') or not row.get('title'):return False
        try:
            bits=[int(x) for x in str(row['timestamp']).split(':')]; value=bits[-1]+60*bits[-2]+3600*bits[-3] if len(bits)==3 else bits[-1]+60*bits[-2]
        except Exception:return False
        starts.append(float(value))
    return all(0<=x<duration for x in starts) and all(b>a for a,b in zip(starts,starts[1:]))

def _dssc_metadata_ok(md,chapters):
    if not isinstance(md,dict) or not str(md.get('title','')).strip() or not str(md.get('description','')).strip():return False
    if not isinstance(md.get('tags'),list) or len(md['tags'])==0 or not isinstance(md.get('chapters'),list):return False
    if len(md['chapters'])!=len(chapters):return False
    if any(not isinstance(a,dict) or not isinstance(b,dict) or (a.get('timestamp'),a.get('title'))!=(b.get('timestamp'),b.get('title')) for a,b in zip(md['chapters'],chapters)):return False
    desc=md['description'].lower()
    return 'https://ko-fi.com/deepspacesocialclub' in desc and 'spotify' not in desc and 'produced, mixed & mastered by deep space social club.' in desc

def dssc_upload_preflight(ep, approval=False):
    ep=Path(ep); contract_path=ep/'episode.json'; d=load_json(contract_path,{})
    visuals=d.get('visuals') or {}; mix=d.get('mix') or {}; mastering=d.get('mastering') or {}; md=d.get('metadata') or {}
    if not md: md=load_json(ep/'metadata.json',{}) or load_json(metadata_path(ep),{})
    video=_contract_file(ep,(d.get('verification') or {}).get('final_video'))
    if not video: video=ep/'dssc_final.mp4'
    hero=_contract_file(ep,visuals.get('hero'),ep/'hero.png')
    thumbnail=_contract_file(ep,visuals.get('thumbnail'),hero)
    audio=_contract_file(ep,mix.get('audio'))
    mastering_tracks=mastering.get('tracks') or []
    mastered_ok=bool(mastering.get('reference')) and bool(mastering_tracks) and all(isinstance(x,dict) and bool(_contract_file(ep,x.get('output') or x.get('path'))) and _contract_file(ep,x.get('output') or x.get('path')).is_file() for x in mastering_tracks)
    mix_probe=_probe_av(audio); media_probe=_probe_av(video)
    chapters=mix.get('chapters') or []
    checks={'contract':contract_path.is_file() and isinstance(d,dict) and bool(str(d.get('title','')).strip()),'mastering':mastered_ok,'mix':bool(mix_probe.get('ok') and 'audio' in mix_probe.get('kinds',[])),'media':bool(media_probe.get('ok') and {'video','audio'}<=set(media_probe.get('kinds',[]))),'thumbnail':bool(validate_image(thumbnail)),'metadata':_dssc_metadata_ok(md,chapters),'chapters':_dssc_chapters_ok(chapters,float(mix_probe.get('duration') or 0)),'approval':bool(approval)}
    blockers=[k for k,v in checks.items() if not v]
    payload={'upload_state':'ready' if not blockers else 'blocked','checks':checks,'blockers':blockers,'paths':{'episode':str(contract_path),'audio':str(audio or ''),'video':str(video),'hero':str(hero),'thumbnail':str(thumbnail)},'chapter_count':len(mix.get('chapters') or []),'updated_at':now()}
    target=ep/'publishing'/'upload_preflight.json'; target.parent.mkdir(exist_ok=True); target.write_text(json.dumps(payload,indent=2,ensure_ascii=False),encoding='utf-8'); manifest_event(ep,'dssc_upload_preflight',state=payload['upload_state'],blockers=blockers)
    return payload

def chapter_source(ep):
    """Use a pipeline-produced chapter text/JSON file; never invent timestamps."""
    ep=Path(ep)
    if episode_pipeline(ep)=="deep-space-social-club":
        contract=load_json(ep/"episode.json",{}); rows=(contract.get("mix") or {}).get("chapters") or []
        if rows:
            text="\n".join(f"{x.get('timestamp','')} {x.get('title','')}" for x in rows if x.get('timestamp') and x.get('title'))
            if text: return text, "episode.json:mix.chapters"
    candidates = [p for p in ep.rglob("*") if p.is_file() and ("chapter" in p.name.lower() or "description" in p.name.lower())]
    for p in candidates:
        if p.suffix.lower() not in (".txt", ".md", ".json"): continue
        try:
            raw=p.read_text(encoding="utf-8")
            if p.suffix.lower()==".json":
                obj=json.loads(raw); raw=obj.get("chapters") or obj.get("youtube_chapters") or ""
                if isinstance(raw,list): raw="\n".join(str(x.get("timestamp",x.get("time","")))+" "+str(x.get("title",x.get("label",""))) for x in raw)
            if re.search(r"(?:^|\n)\s*\d{1,2}:\d{2}(?::\d{2})?\s+\S", str(raw)): return str(raw).strip(), str(p.relative_to(ep)).replace("\\","/")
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

ASSET_EXTS={".png",".jpg",".jpeg",".webp"}
ASSET_BUCKETS={
    "split-node":["cast_refs","cast_refs/real","cast_refs/logos","image-assets","style_sheets","props","locations"],
    "split-node-shorts":["cast_refs","image-assets","style_sheets"],
    "crayon-diet":["cast_refs","voice_refs","image-assets","style_sheets"],
    "crayon-lore":["cast_refs","cast_refs/logos","image-assets","style_sheets","voice_refs"],
    "consciousness-protocol":["cast_refs","image-assets","style_sheets","voice_refs"],
}
def _asset_category(root,p):
    try: rel=p.relative_to(root).as_posix().lower()
    except ValueError: rel=p.name.lower()
    for bucket in sorted(ASSET_BUCKETS.get(next((k for k,v in PIPELINES.items() if v.get('root')==root),''),[]),key=len,reverse=True):
        if rel==bucket or rel.startswith(bucket+'/'): return bucket.split('/')[0]
    return p.parent.name or 'root'
def _asset_roots(pipe=""):
    roots=[]
    for key,cfg in PIPELINES.items():
        if pipe and key!=pipe: continue
        root=Path(cfg.get("root",ROOT))
        if root.exists(): roots.append((key,root))
    return roots
def _asset_library(w):
    """Return safe, searchable image refs from all configured pipeline libraries."""
    out=[]; seen=set(); pipe=w.get("pipeline","") if w else ""
    for key,root in _asset_roots(""):
        for p in root.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in ASSET_EXTS or p.stat().st_size<1000: continue
            try: relpath=p.relative_to(root).as_posix()
            except ValueError: relpath=p.name
            if relpath.lower().startswith('episodes/'): continue
            real=str(p.resolve()).lower()
            if real in seen: continue
            seen.add(real)
            out.append({"id":hashlib.sha1(real.encode()).hexdigest()[:16],"name":p.name,"path":str(p),"relative":p.relative_to(root).as_posix(),"pipeline":key,"category":_asset_category(root,p),"kind":"image","size":p.stat().st_size,"url":"/api/library-asset?path="+urllib.parse.quote(str(p))})
            if len(out)>=3000:return out
    return out

def _shot_review(w):
    """Build a reviewable shot list from real persisted state, never fabricated text."""
    ep=workflow_episode_dir(w); candidates=[]; paths=[]
    if ep:
        paths.extend(ep/name for name in ("scene_board.json","shot_list.json","episode_manifest.json",".resume_state.json","image_ideas.json"))
    state_path=Path(str(w.get("resume_state") or (w.get("values") or {}).get("resume_disk_state") or ""))
    if state_path.is_file() and state_path not in paths: paths.append(state_path)
    for p in paths:
        if not p.is_file(): continue
        obj=load_json(p,{})
        if isinstance(obj,list) and p.name=="image_ideas.json":
            candidates.extend({"id":i,"prompt":v,"narration":"","refs":[]} for i,v in enumerate(obj) if isinstance(v,str))
        for key in ("shots","shot_list","scene_board","scenes"):
            value=obj.get(key) if isinstance(obj,dict) else None
            if isinstance(value,list): candidates.extend(value)
    shots=[]
    seen=set()
    for i,s in enumerate(candidates):
        if not isinstance(s,dict): continue
        refs=s.get("image_refs") or s.get("refs") or s.get("references") or s.get("ref_paths") or []
        if isinstance(refs,str): refs=[refs]
        sid=review_shot_id(s,i)
        item={"id":sid,"index":i,"source_index":i,"narration":s.get("narration") or s.get("narration_text") or s.get("sentence") or "","scene":s.get("scene") or "","prompt":s.get("prompt") or s.get("review_prompt") or s.get("_verified_prompt") or "","character":s.get("character") or s.get("characters") or "NONE","character_role":s.get("character_role") or "","shot_type":s.get("shot_type") or "","is_chapter":bool(s.get("is_chapter")),"chapter_num":s.get("chapter_num"),"chapter_title":s.get("chapter_title") or "","image_path":s.get("image_path") or "","refs":[str(x) for x in refs],"is_character":bool(s.get("character") and str(s.get("character")).upper()!="NONE"),"ref_notes":s.get("ref_notes") or ""}
        sig=(item["id"],item["narration"],item["prompt"])
        if sig in seen: continue
        seen.add(sig);shots.append(item)
    review_path=ROOT/".workflow_shot_reviews"/(safe_id(str(w.get("id","")))+".json")
    review=load_json(review_path,{}) if review_path.is_file() else (w.get("shot_review") or {})
    rows=review.get("shots",[]) if isinstance(review,dict) else []
    by_id={str(x.get("id")):x for x in rows if isinstance(x,dict)}
    for i,item in enumerate(shots):
        row=by_id.get(str(item["id"])) or (rows[i] if i<len(rows) and isinstance(rows[i],dict) else {})
        if row:
            for key in ("prompt","refs","scene","ref_notes","llm_refs","prepared_by","is_chapter","chapter_num","chapter_title","image_path","user_modified","review_touched","prompt_source"):
                if key in row:item[key]=row[key]
    return shots

_REVIEW_MODULES = {}


def _review_episode_dir(w):
    """Resolve exactly the workflow episode, creating only that folder if needed."""
    ep = workflow_episode_dir(w)
    if ep is not None:
        return ep
    pipe = str(w.get("pipeline", ""))
    cfg = PIPELINES.get(pipe) or {}
    vals = w.get("values") or {}
    raw = vals.get("episode_num") or vals.get("episode") or w.get("resume_episode")
    try:
        if raw not in (None, ""):
            ep = Path(cfg.get("root", ROOT)) / "episodes" / f"ep{int(raw):03d}"
            ep.mkdir(parents=True, exist_ok=True)
            return ep
    except (TypeError, ValueError, OSError):
        pass
    return None


def _load_review_pipeline(pipe):
    """Load the real pipeline module without entering its CLI main()."""
    if pipe in _REVIEW_MODULES:
        return _REVIEW_MODULES[pipe]
    scripts = {
        "split-node": ROOT / "system_breakers.py",
        "crayon-lore": ROOT / "Crayon Lore" / "crayon_lore.py",
    }
    script = scripts.get(pipe)
    if not script or not script.is_file():
        raise RuntimeError(f"review_pipeline_unavailable:{pipe}")
    import importlib.util
    parent = str(script.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    name = f"system_breakers_review_{pipe.replace('-', '_')}"
    spec = importlib.util.spec_from_file_location(name, script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"review_pipeline_import_failed:{pipe}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _REVIEW_MODULES[pipe] = mod
    return mod


def _review_state(w):
    raw = str(w.get("resume_state") or (w.get("values") or {}).get("resume_disk_state") or "")
    if raw and Path(raw).is_file():
        return load_json(Path(raw), {})
    return {}


def _review_runtime_env(w):
    vals = w.get("values") or {}
    pipe = str(w.get("pipeline", ""))
    keys = ("IMAGE_BACKEND", "IMAGE_MODEL", "STYLE", "RESOLUTION", "STYLE_REF",
            "REGEN_IMAGES", "REGEN_CLIPS", "EPISODE_RESUME")
    old = {k: os.environ.get(k) for k in keys}
    updates = {
        "IMAGE_BACKEND": str(vals.get("image_backend") or "codex"),
        "IMAGE_MODEL": str(vals.get("image_model") or "gpt-image-2"),
        "STYLE": str(vals.get("style") or "arcane"),
        "RESOLUTION": str(vals.get("resolution") or "1440p"),
        # Preparation must never delete an existing character panel.
        "REGEN_IMAGES": "0",
        "REGEN_CLIPS": "0",
    }
    if pipe == "crayon-lore":
        updates["EPISODE_RESUME"] = str(w.get("resume_episode") or vals.get("episode_num") or "")
    for key, value in updates.items():
        if value:
            os.environ[key] = value
    return old


def _restore_runtime_env(old):
    for key, value in old.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def _prepare_review_sync(wid):
    """Run the production prompt/ref decisions and persist them for the modal."""
    with LOCK:
        w = workflow_state(wid)
    if not w:
        raise RuntimeError("workflow_not_found")
    pipe = str(w.get("pipeline", ""))
    if pipe not in REVIEW_PIPELINES:
        raise RuntimeError(f"shot_review_not_supported:{pipe}")
    mod = _load_review_pipeline(pipe)
    saved = _review_state(w)
    raw_shots = saved.get("shots") if isinstance(saved.get("shots"), list) else []
    if not raw_shots:
        raw_shots = _shot_review(w)
    if not raw_shots:
        raise RuntimeError("shot_list_not_persisted")
    raw_shots = [dict(x) for x in raw_shots if isinstance(x, dict)]
    vals = w.get("values") or {}
    topic = str(vals.get("topic") or vals.get("subject") or saved.get("topic") or "").strip()
    character_sheets = (saved.get("character_sheets") or saved.get("bible") or {})
    ep = _review_episode_dir(w)
    if ep is None:
        raise RuntimeError("episode_directory_not_found")
    sheets_dir = ep / str(getattr(mod, "CHAR_SHEETS_DIR_NAME", "character_sheets"))
    sheets_dir.mkdir(parents=True, exist_ok=True)
    old_env = _review_runtime_env(w)
    try:
        backend = str(vals.get("image_backend") or "codex").strip().lower()
        sheets = {}
        # This is the same panels-first pass as production. Codex deliberately
        # skips generated panels, matching its normal real/stylized-ref path.
        if pipe == "crayon-lore" or backend != "codex":
            build_sheets = getattr(mod, "_build_all_character_sheets", None)
            if build_sheets:
                sheets = build_sheets(raw_shots, character_sheets, sheets_dir,
                                      70000 + int(w.get("resume_episode") or 0),
                                      sheets_cache={}) or {}
        brand_assets = {}
        scan_brands = getattr(mod, "_scan_brand_assets", None)
        if scan_brands:
            brand_assets = scan_brands() or {}
        rows = []
        for i, shot in enumerate(raw_shots):
            sid = review_shot_id(shot, i)
            shot["review_id"] = sid
            is_chapter = bool(shot.get("is_chapter"))
            prompt = str(shot.get("review_prompt") or shot.get("prompt") or "").strip()
            card_refs = []
            card_notes = ""
            if is_chapter:
                plan = getattr(mod, "_review_chapter_plan", None)
                if plan:
                    prompt, card_refs, card_notes = plan(shot, topic, raw_shots, brand_assets)
                elif not prompt:
                    prompt = str(shot.get("scene") or shot.get("chapter_title") or "Chapter card background")
            elif not prompt:
                prompt = str(getattr(mod, "_build_shot_prompt")(shot, character_sheets) or "").strip()
                style_inject = getattr(mod, "_style_inject", None)
                if style_inject:
                    prompt = (prompt + " " + str(style_inject(
                        allow_logo=bool(getattr(mod, "_is_business_shot", lambda x: False)(shot)))
                    ).strip()).strip()
                relevance = getattr(mod, "_ensure_shot_prompt_relevant", None)
                if relevance and topic:
                    try:
                        prompt = str(relevance(prompt, shot, character_sheets, None, topic) or prompt).strip()
                    except Exception:
                        pass
            if is_chapter:
                refs, notes = card_refs, card_notes
                llm_refs = {"brands": [], "characters": []}
            else:
                ref_check = getattr(mod, "_llm_shot_ref_check", lambda *a, **k: {"brands": [], "characters": []})
                llm_refs = ref_check(shot, brand_assets, topic) or {"brands": [], "characters": []}
                select_refs = getattr(mod, "_select_shot_refs")
                refs, notes = select_refs(shot, sheets, brand_assets, llm_refs=llm_refs)
            refs = [str(x) for x in (refs or []) if str(x).strip()]
            rows.append({
                "id": sid,
                "index": i,
                "source_index": i,
                "narration": str(shot.get("narration") or shot.get("narration_text") or shot.get("sentence") or ""),
                "scene": str(shot.get("scene") or ""),
                "character": shot.get("character") or shot.get("characters") or "NONE",
                "character_role": shot.get("character_role") or "",
                "shot_type": shot.get("shot_type") or "",
                "is_chapter": is_chapter,
                "chapter_num": shot.get("chapter_num"),
                "chapter_title": shot.get("chapter_title") or "",
                "image_path": shot.get("image_path") or "",
                "is_character": bool(shot.get("character") and str(shot.get("character")).upper() != "NONE"),
                "prompt": prompt,
                "refs": refs,
                "ref_notes": str(notes or ""),
                "llm_refs": llm_refs,
                "prepared_by": "normal-pipeline-ref-selection",
                "user_modified": False,
                "review_touched": False,
                "prompt_source": "normal-pipeline",
            })
        review = {"version": 2, "status": "prepared", "pipeline": pipe,
                  "prepared_at": now(), "shots": rows}
        review_dir = ROOT / ".workflow_shot_reviews"
        review_dir.mkdir(exist_ok=True)
        review_path = review_dir / (safe_id(wid) + ".json")
        review_path.write_text(json.dumps(review, indent=2, ensure_ascii=False), encoding="utf-8")
        with LOCK:
            w = workflow_state(wid)
            if not w:
                raise RuntimeError("workflow_not_found")
            w["shot_review"] = review
            w["shot_review_file"] = str(review_path)
            w["review_preparation"] = {"status": "ready", "updated_at": now(),
                                       "shot_count": len(rows)}
            w.setdefault("logs", []).append({"time": now(),
                "message": f"Prepared normal image references and prompts for {len(rows)} shots."})
            save_workflows()
        return review
    finally:
        _restore_runtime_env(old_env)


def _prepare_review_worker(wid):
    try:
        with REVIEW_PREP_LOCK:
            REVIEW_PREPARATIONS[wid] = {"status": "preparing", "started_at": now()}
        review = _prepare_review_sync(wid)
        with REVIEW_PREP_LOCK:
            REVIEW_PREPARATIONS[wid] = {"status": "ready", "updated_at": now(),
                                        "shot_count": len(review.get("shots", []))}
    except Exception as exc:
        with REVIEW_PREP_LOCK:
            REVIEW_PREPARATIONS[wid] = {"status": "failed", "updated_at": now(),
                                        "error": str(exc)}
        with LOCK:
            w = workflow_state(wid)
            if w:
                w["review_preparation"] = REVIEW_PREPARATIONS[wid]
                w.setdefault("logs", []).append({"time": now(),
                    "message": f"Image-reference preparation failed: {exc}"})
                save_workflows()


def start_review_preparation(wid):
    with REVIEW_PREP_LOCK:
        current = REVIEW_PREPARATIONS.get(wid) or {}
        if current.get("status") == "preparing":
            return current
        if current.get("status") == "ready":
            return current
    with LOCK:
        w = workflow_state(wid)
    persisted = dict((w or {}).get("review_preparation") or {})
    if persisted.get("status") == "ready" and Path(str((w or {}).get("shot_review_file") or "")).is_file():
        with REVIEW_PREP_LOCK:
            REVIEW_PREPARATIONS[wid] = persisted
        return persisted
    with REVIEW_PREP_LOCK:
        REVIEW_PREPARATIONS[wid] = {"status": "preparing", "started_at": now()}
        threading.Thread(target=_prepare_review_worker, args=(wid,),
                         name=f"shot-review-{wid[:8]}", daemon=True).start()
        return REVIEW_PREPARATIONS[wid]


def review_preparation_status(wid):
    with REVIEW_PREP_LOCK:
        current = dict(REVIEW_PREPARATIONS.get(wid) or {})
    if current:
        return current
    with LOCK:
        w = workflow_state(wid)
    return dict((w or {}).get("review_preparation") or {"status": "not_started"})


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
    pipeline=episode_pipeline(p); contract=load_json(p/"episode.json",{}) if pipeline=="deep-space-social-club" else {}
    if pipeline=="deep-space-social-club": md=contract.get("metadata") or md
    chapters, chapter_file = chapter_source(p)
    state=manifest.get("stage", "complete" if any(x["kind"]=="video" for x in files) else "setup")
    if pipeline=="deep-space-social-club":
        state=contract.get("stage") or state
        pub=load_json(p/"publishing"/"publish_state.json",{})
        if pub.get("state"): state="published" if pub.get("state")=="complete" else "publishing-"+str(pub.get("state"))
        elif contract.get("verification",{}).get("final_video") or (p/"dssc_final.mp4").is_file(): state="complete"
    return {"id":p.name,"path":str(p),"pipeline":pipeline,"state":state,"channel":episode_channel(p),"file_count":count,"bytes":size,"size":human_size(size),"manifest":manifest,"metadata":md,"chapter_source":chapter_file,"chapters_available":bool(chapters),"files":files[:300],"updated":datetime.fromtimestamp(p.stat().st_mtime,timezone.utc).isoformat()}

def aria_status():
    configured=os.getenv("ARIA_EXE")
    exe=Path(configured) if configured else Path(r"F:/aaaaaVIBECODING/aria/aria-server-q8.exe")
    if not exe.is_file(): exe=Path(r"F:/aaaaaVIBECODING/aria/aria-server.exe")
    model=Path(os.getenv("ARIA_MODEL",r"F:/aaaaaVIBECODING/aria/models/medium"))
    server=os.getenv("ARIA_SERVER_URL",f"http://127.0.0.1:{os.getenv('ARIA_SERVER_PORT','8321')}")
    try:
        r=urllib.request.urlopen(server.rstrip('/')+"/health",timeout=1)
        if r.status==200: return {"available":True,"status":"connected","server":server,"path":str(exe)}
    except Exception: pass
    if not exe.is_file(): return {"available":False,"status":"missing_executable","path":str(exe)}
    if not model.is_dir(): return {"available":False,"status":"missing_model","path":str(model)}
    try:
        r=subprocess.run([str(exe),"-m",str(model),"--info"],cwd=str(exe.parent),capture_output=True,text=True,timeout=15)
        return {"available":r.returncode==0,"status":"connected" if r.returncode==0 else "ping_failed","path":str(exe),"output":(r.stdout+r.stderr)[-500:]}
    except Exception as e: return {"available":False,"status":"ping_error","error":str(e),"path":str(exe)}

def pixabay_configured():
    if os.getenv('PIXABAY_API_KEY'):
        return True
    # The shared Pixabay module contains the existing configured fallback key.
    try:
        import importlib.util
        path = ROOT / 'pixabay_music.py'
        if not path.exists():
            return False
        spec = importlib.util.spec_from_file_location('dssc_pixabay_health', path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return bool(getattr(mod, 'API_KEY', ''))
    except Exception:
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
        dp=ROOT/'Consciousness Protocol'/'discord_bot.py'
        if dp.exists():
            spec=importlib.util.spec_from_file_location('cp_discord_health',dp); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            result={}
            def _discord_probe():
                try: result['value']=mod.test()
                except Exception: result['value']={}
            th=threading.Thread(target=_discord_probe,daemon=True); th.start(); th.join(5.0)
            discord_bots=bool((result.get('value') or {}).get('ok'))
    except Exception: discord_bots=False
    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=31) as pool:
            stable_audio=any(pool.map(port,range(7860,7891)))
    except Exception: stable_audio=False
    return {"pockettts":port(8769),"bonsai":port(8081),"local_gemma":port(_LOCAL_PORT),"stable_audio_3":stable_audio,"aria":aria_status(),"rack4master":port(int(os.getenv('RACK4MASTER_PORT','8788'))),"pixabay":pixabay_configured(),"discord_bots":discord_bots,"control":True}

def json_response(h, code, obj):
    raw=json.dumps(obj,ensure_ascii=False).encode()
    h.send_response(code);h.send_header("Content-Type","application/json; charset=utf-8");h.send_header("Content-Length",str(len(raw)));h.end_headers();h.wfile.write(raw)

IDEA_SCORING_PROFILES = {
    "split-node": {
        "dimensions": ["system_relevance", "evidence_potential", "hook_strength", "visual_production_fit"],
        "focus": "real or fictional stories about loopholes, hacks, exploits, arbitrage, or people beating systems; reward concrete mechanisms and strong visual documentary potential"
    },
    "split-node-shorts": {
        "dimensions": ["instant_hook", "retention_potential", "novelty", "short_form_visual_fit"],
        "focus": "a single immediately understandable money, loophole, or system-exploit story that can sustain a high-retention vertical short"
    },
    "crayon-diet": {
        "dimensions": ["debate_potential", "conflict", "comedic_energy", "cultural_relevance"],
        "focus": "a topic that four chaotic characters can argue from opposing positions while Big Tony can fairly score the exchange"
    },
    "deep-space-social-club": {"dimensions":["genre_fit","mood_fit","title_strength","listener_appeal"],"focus":"title-led electronic music sets for Deep Space Social Club; return distinctive musical concepts suitable for the requested length"},
    "consciousness-protocol": {
        "dimensions": ["relaxation_fit", "subconscious_depth", "narrative_sustainability", "listener_value"],
        "focus": "sleep, hypnosis, meditation, affirmations, visualization, subconscious exploration, or personal transformation; reward a topic that can sustain a long calming guided journey"
    }
}

def _dssc_genre_aliases():
    aliases={
        "deep progressive synthwave":"deep-progressive-synthwave",
        "deep progressive wave":"deep-progressive-synthwave",
        "progressive synthwave":"progressive-synthwave",
        "night drive synthwave":"night-drive-synthwave",
        "retro synthwave":"retro-synthwave",
        "deep synthwave":"deep-synthwave",
        "psychedelic progressive":"psychedelic-progressive",
        "progressive house":"progressive-house",
        "deep space breakbeat":"deep-space-breakbeat",
        "retro space funk":"retro-space-funk",
        "acid space house":"acid-space-house",
        "psychedelic nu disco":"psychedelic-nu-disco",
        "jazz electronica":"jazztronica",
        "jazz electronic":"jazztronica",
        "jazz hop":"jazz-hop",
        "lo fi jazz":"lo-fi-jazz",
        "jazz funk":"jazz-funk",
        "jazz house":"jazz-house",
        "acid jazz":"acid-jazz",
        "nu jazz":"nu-jazz",
        "space house":"space-house",
        "cosmic disco":"cosmic-disco",
        "ambient house":"ambient-house",
        "hypnotic space techno":"hypnotic-space-techno",
        "balearic cosmic":"balearic-cosmic",
        "drum n bass":"drum-and-bass",
        "drum and bass":"drum-and-bass",
        "drum bass":"drum-and-bass",
        "drumnbass":"drum-and-bass",
        "dnb":"drum-and-bass",
        "super minimal deep tech":"super-minimal-deep-tech-house",
        "minimal deep tech house":"super-minimal-deep-tech-house",
        "minimal deep tech":"super-minimal-deep-tech-house",
        "minimal tech house":"super-minimal-deep-tech-house",
        "deep tech house":"super-minimal-deep-tech-house",
        "deep tech":"super-minimal-deep-tech-house",
        "nonstop beat":"non-stop-beat",
        "continuous beat":"non-stop-beat",
        "uninterrupted beat":"non-stop-beat",
        "synthwave":"synthwave",
        "psyhouse":"psyhouse",
        "80s":"80s",
        "90s":"90s",
    }
    for canonical in getattr(DSSC_TITLE_RESEARCH,"CANONICAL_GENRES",()):
        aliases.setdefault(canonical.replace("-"," "),canonical)
    return aliases


def _dssc_normalise_genre(raw):
    source=str(raw or "").strip()
    if not source:return "space-house"
    text=re.sub(r"[^a-z0-9]+", " ", source.lower()).strip()
    aliases=_dssc_genre_aliases()
    matches=[]
    for phrase,key in sorted(aliases.items(),key=lambda x:len(x[0]),reverse=True):
        if not phrase:continue
        pattern=r"(?<![a-z0-9])"+re.escape(phrase)+r"(?![a-z0-9])"
        for match in re.finditer(pattern,text):
            if any(match.start()<end and start<match.end() for start,end,_ in matches):continue
            matches.append((match.start(),match.end(),key))
    matches.sort(key=lambda x:x[0])
    profiles=[]
    for _,_,key in matches:
        if key not in profiles:profiles.append(key)
    return "+".join(profiles) if profiles else text.replace(" ","-")


def _dssc_title_copies_reference(title, references):
    lowered=str(title).casefold()
    if "funkyverse" in lowered or "jungle wizard" in lowered or "junglewizards" in lowered:
        return True
    words=re.findall(r"[a-z0-9]+",str(title).lower())
    if len(words)<5:return False
    grams={" ".join(words[i:i+5]) for i in range(len(words)-4)}
    for row in references:
        ref_words=re.findall(r"[a-z0-9]+",str(row.get("title","")).lower())
        ref_grams={" ".join(ref_words[i:i+5]) for i in range(max(0,len(ref_words)-4))}
        if grams & ref_grams:return True
    return False


def _dssc_clean_json(text):
    text=re.sub(r"^```(?:json)?|```$","",str(text or "").strip(),flags=re.I|re.M).strip()
    if text.startswith("{") and "[" in text:
        text=text[text.find("["):]
    if "[" in text and "]" in text:
        text=text[text.find("["):text.rfind("]")+1]
    return json.loads(text)


IDEA_LLM_MODEL = "bonsai-27b-q1_0"

def _dssc_idea_model(url):
    # All editorial idea generation uses the designated Gemma model.
    return IDEA_LLM_MODEL


def _generate_dssc_ideas(topic,count):
    if DSSC_TITLE_RESEARCH is None:
        raise RuntimeError("DSSC title research module is unavailable")
    research=DSSC_TITLE_RESEARCH.refresh_research()
    context=DSSC_TITLE_RESEARCH.prompt_context(research)
    dims=IDEA_SCORING_PROFILES["deep-space-social-club"]["dimensions"]
    genres=", ".join(DSSC_TITLE_RESEARCH.CANONICAL_GENRES)
    mash_options="\n".join(
        f"{('DNB GENRE-MASH OPTIONS' if anchor == 'drum-and-bass' else anchor.upper() + ' MASH OPTIONS')}: "
        + ", ".join(f"{anchor} + {partner}" for partner in partners)
        for anchor, partners in DSSC_TITLE_RESEARCH.GENRE_MASH_FAMILIES.items()
    )
    seed=str(topic or "").strip() or "an original Deep Space Social Club long-form electronic set"
    canonical=set(getattr(DSSC_TITLE_RESEARCH,"CANONICAL_GENRES",()))
    requested_profiles=[part for part in _dssc_normalise_genre(seed).split("+") if part in canonical]
    if len(requested_profiles)>=2:
        requested_directive=(
            "REQUESTED GENRE DIRECTIVE: the seed explicitly requests "
            + " + ".join(requested_profiles)
            + ". Use at least one requested component in every returned idea and include the exact direct mash `"
            + "+".join(requested_profiles)
            + "` in at least one idea."
        )
    elif requested_profiles:
        requested_directive=(
            "REQUESTED GENRE DIRECTIVE: the seed explicitly requests "
            + requested_profiles[0]
            + ". Use that exact canonical profile in at least one returned idea."
        )
    else:
        requested_directive="REQUESTED GENRE DIRECTIVE: no genre was explicitly named in the seed; choose from the canonical options."
    prompt=(f"Generate {count} original Deep Space Social Club YouTube episode ideas.\n"
            "The output title is the real video title, not an internal concept name.\n"
            "Use The Funkyverse's high-view title grammar as the primary click layer: conversational, personal, mysterious, discovery-led, destiny-led, nostalgic, healing, subconscious or alternate-timeline language.\n"
            "Use jungle wizard's high-view grammar as the secondary search layer: concise duration/format, visual-era descriptor, specific electronic genre, adjacent genre and listening use-case when it improves discoverability.\n"
            "Blend those patterns with original Deep Space Social Club cosmic/retro-futurist identity. Do not copy, lightly rewrite, quote or combine any existing reference title. Never copy a contiguous phrase of five or more words from a reference title.\n"
            "Create a different title angle for every item. Make the title readable and compelling before any optional searchable tail. Do not use channel names, artist names or existing song names. Do not promise guaranteed virality.\n"
            f"The genre field must be either one canonical value from this list: {genres}, or a two-genre mash written exactly as 'genre-a + genre-b', with both components taken from that list. Use only the valid genre-mash families listed below; do not invent a genre or silently drop one component.\n{mash_options}\n"
            f"Return JSON array only. Every item must contain exactly a title string, a genre string, and a scores object with exactly these integer keys from 0 to 100: {', '.join(dims)}. Also include total_score as the arithmetic mean of those four scores.\n"
            f"SEED / ANGLE FROM THE DSSC SETUP FORM: {seed}\n\n{context}\n\n{requested_directive}")
    try:
        # Use the control-plane LLM selection here too. The DSSC ideas path
        # previously bypassed it and always called LM Studio, even though the
        # default settings select Codex. This made the button show "failed to
        # fetch" whenever LM Studio was unavailable.
        raw=_ideas_llm_text({}, prompt)
        if not raw:
            raise RuntimeError("empty idea response")
        parsed=_dssc_clean_json(raw)
    except Exception as exc:
        print(f"[DSSC IDEAS] LLM/research generation failed: {type(exc).__name__}")
        return []
    if isinstance(parsed,dict):parsed=parsed.get("ideas",[])
    if not isinstance(parsed,list):return []
    references=[row for source in research.get("sources",[]) for row in source.get("top_15_by_views",[])]
    out=[]
    for index,item in enumerate(parsed):
        if not isinstance(item,dict):continue
        title=str(item.get("title") or "").strip().strip('"')
        if not title or _dssc_title_copies_reference(title,references):continue
        genre_raw=str(item.get("genre") or "").strip()
        genre_profile=_dssc_normalise_genre(genre_raw)
        genre_profiles=[part for part in genre_profile.split("+") if part]
        canonical=set(getattr(DSSC_TITLE_RESEARCH,"CANONICAL_GENRES",()))
        if not genre_profiles or len(genre_profiles)>2 or any(part not in canonical for part in genre_profiles):
            genre_profiles=["space-house"]
        genre_profile="+".join(genre_profiles)
        genre_display=" + ".join(genre_profiles)
        raw_scores=item.get("scores") or {}
        scores={key:max(0,min(100,int(raw_scores.get(key,0) or 0))) for key in dims}
        total=round(sum(scores.values())/len(dims))
        out.append({**item,"id":f"idea-{index+1}","title":title,"genre":genre_display,"genre_input":genre_raw,"genre_profile":genre_profile,"genre_profiles":genre_profiles,"score":total,"total_score":total,"scores":scores,"scoring_profile":"deep-space-social-club","title_style_research":DSSC_TITLE_RESEARCH.research_summary(research)})
        if len(out)>=count:break
    return out


def _ideas_llm_text(payload, prompt):
    settings=load_settings(); provider=str(settings.get("llm_provider","bonsai")).lower(); model=str(settings.get("llm_models",{}).get(provider) or "")
    if provider == "codex":
        try:
            result=subprocess.run(["codex.cmd","exec","--skip-git-repo-check","-c",f'model="{model}"'],input=prompt,capture_output=True,text=True,timeout=420,cwd=str(ROOT),shell=True)
            if result.returncode==0 and result.stdout.strip(): return result.stdout.strip()
            print(f"[IDEAS] Codex failed: {result.stderr[-500:]}")
        except Exception as exc: print(f"[IDEAS] Codex unavailable: {type(exc).__name__}")
        return ""
    if provider == "bonsai":
        return _local_llm_text([{"role":"system","content":"You are a precise editorial idea selector. JSON only."},{"role":"user","content":prompt}], max_tokens=2400, temperature=0.35, timeout=420)
    req=urllib.request.Request(os.environ.get("LLM_BASE_URL", _LOCAL_CHAT_URL),data=json.dumps({"model":model or IDEA_LLM_MODEL,"messages":[{"role":"system","content":"You are a precise editorial idea selector. JSON only."},{"role":"user","content":prompt}],"temperature":0.35}).encode(),headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=90) as resp: return str(json.loads(resp.read().decode())["choices"][0]["message"]["content"])


def generate_llm_ideas(topic, articles, count=10, pipeline="split-node", source_mode="rss", series=None):
    """Generate and rank ideas using the selected channel's scoring profile."""
    count=max(1,min(30,int(count or 10)))
    if pipeline=="deep-space-social-club":
        return _generate_dssc_ideas(topic,count)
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
        raise ValueError("A Consciousness Protocol series is required")
    series_context=(f"Selected series: {series_cfg['label']}\nSeries specification: {series_cfg.get('series_spec','')}\nVisual style: {series_cfg.get('visual_style','')}\nMusic style: {series_cfg.get('music_style','')}" if series_cfg else "")
    prompt=(f"Generate {count} {('fictional story' if fictional else 'factual')} video title ideas for the {pipeline} channel.\n"
            f"Channel scoring focus: {profile['focus']}.\n"
            f"Score every idea on these dimensions from 0 to 100: {dims}.\n"
            "Return JSON array only. Each item must contain a concise video title and a scores object with exactly those dimension keys. Do not write a hook, description, synopsis, story premise, outline, or production brief. The title is all the user sees before selection. "
            "Also include total_score as the arithmetic mean of the dimension scores. " + series_context + "\n" + instruction + "\n"
            f"Topic: {topic or '(choose from sources)'}\nSources:\n{source}")
    try:
        text=_ideas_llm_text({},prompt)
        if not text: return []
        text=re.sub(r"^```(?:json)?|```$","",text.strip(),flags=re.I|re.M).strip()
        data=json.loads(text)
        if isinstance(data,dict): data=data.get("ideas",[])
        out=[]
        dims=profile["dimensions"]
        for i,item in enumerate(data[:count]):
            if pipeline=="consciousness-protocol":
                if isinstance(item,str): item={"title":item}
                if not isinstance(item,dict): continue
                # CP ideas are intentionally permissive: do not reject, rewrite,
                # deduplicate, or replace anything returned by the LLM.
                item={**item,"id":f"idea-{i+1}","series":series}
                item.setdefault("title",item.get("topic") or item.get("name") or f"CP idea {i+1}")
                out.append(item)
                continue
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

def _kill_aria_executable():
    """Terminate only the ARIA server process used by System Breakers."""
    port=str(os.getenv('ARIA_SERVER_PORT','8321'))
    try:
        raw=subprocess.check_output(['netstat','-ano'],text=True,stderr=subprocess.DEVNULL)
        pids={line.split()[-1] for line in raw.splitlines() if f'127.0.0.1:{port}' in line and 'LISTENING' in line}
        for pid in pids:
            if pid.isdigit(): subprocess.run(['taskkill','/F','/T','/PID',pid],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
        return bool(pids)
    except Exception: return False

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

def _arm_review_timeout(wid, pid):
    """Arm unattended continuation for a waiting review gate.

    Manual edit/continue/skip changes the gate status, so the callback becomes a
    no-op when the user is present. The worker is resumed through the same
    Windows suspend/resume path used by the manual button.
    """
    with LOCK:
        w = workflow_state(wid)
        gate = (w or {}).get("review_gate") or {}
        if not w or gate.get("status") != "waiting":
            return None
        try:
            delay = max(0.0, float(gate.get("deadline", 0.0)) - time.time())
        except (TypeError, ValueError):
            delay = REVIEW_TIMEOUT_SECONDS

    def _auto_continue_review():
        with LOCK:
            current = workflow_state(wid)
            current_gate = (current or {}).get("review_gate") or {}
            if not current or current.get("stage") != "waiting" or current_gate.get("status") != "waiting" or current_gate.get("unlimited"):
                return
            current_gate["status"] = "auto-continuing"
            current_gate["updated_at"] = now()
            save_workflows()
        resumed = control_pid(pid, "resume")
        with LOCK:
            current = workflow_state(wid)
            current_gate = (current or {}).get("review_gate") or {}
            if not current or current_gate.get("status") != "auto-continuing":
                return
            if resumed:
                current_gate["status"] = "auto-continued"
                current_gate["auto_continued_at"] = now()
                current["stage"] = "running"
                current.setdefault("logs", []).append({"time": now(), "message": f"Image-reference review timeout reached after {int(REVIEW_TIMEOUT_SECONDS)} seconds. Continuing pipeline automatically."})
            else:
                current_gate["status"] = "waiting"
                current_gate["updated_at"] = now()
                current["stage"] = "paused"
                current.setdefault("logs", []).append({"time": now(), "message": "Review timeout reached, but the worker could not be resumed. Manual Continue remains available."})
            save_workflows()

    timer = threading.Timer(delay, _auto_continue_review)
    timer.daemon = True
    timer.start()
    return timer


def _start_asset_generation(pipe,category,prompt,refs=None,name=''):
    if pipe not in PIPELINES: raise ValueError('unknown_pipeline')
    root=Path(PIPELINES[pipe]['root']).resolve(); folder=(root/category).resolve()
    if root not in folder.parents and folder!=root: raise ValueError('invalid_asset_folder')
    folder.mkdir(parents=True,exist_ok=True); gid=uuid.uuid4().hex
    clean=re.sub(r'[^A-Za-z0-9._-]+','_',str(name or '')).strip('.')
    if not clean: clean=f'generated_{gid[:10]}.png'
    if not Path(clean).suffix: clean += '.png'
    out=folder/clean
    ASSET_GENERATIONS[gid]={'id':gid,'status':'running','pipeline':pipe,'category':category,'prompt':prompt,'path':str(out),'progress':5}
    def worker():
        try:
            import importlib.util
            spec=importlib.util.spec_from_file_location('sb_providers',ROOT/'providers.py'); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            ASSET_GENERATIONS[gid]['progress']=20
            ok=mod.generate_image(prompt, int(time.time())%1000000, str(out), backend='codex', model='gpt-image-2', ref_images=[str(x) for x in (refs or []) if Path(str(x)).is_file()], width=1280,height=720,timeout=420)
            ASSET_GENERATIONS[gid].update({'status':'complete' if ok and out.is_file() and out.stat().st_size>1000 else 'failed','progress':100 if ok else 0,'error':'' if ok else 'generation_failed'})
        except Exception as e: ASSET_GENERATIONS[gid].update({'status':'failed','progress':0,'error':type(e).__name__+': '+str(e)[:240]})
    threading.Thread(target=worker,daemon=True).start(); return ASSET_GENERATIONS[gid]
def _review_rows_for(wid):
    with LOCK:
        w = workflow_state(wid)
    if not w:
        return None, None
    path = Path(str(w.get("shot_review_file") or ""))
    if not path.is_file():
        path = ROOT / ".workflow_shot_reviews" / f"{safe_id(wid)}.json"
    review = load_json(path, {}) if path.is_file() else _shot_review(w)
    return w, review if isinstance(review, dict) else {}


def _local_model(preferred=""):
    preferred = str(preferred or "").strip()
    if preferred and preferred not in ("auto", "local-model"):
        return preferred
    req = urllib.request.Request(_LOCAL_MODELS_URL)
    with urllib.request.urlopen(req, timeout=8) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    models = data.get("data") or []
    for model in models:
        ident = str(model.get("id") or "").strip()
        if ident:
            return ident
    raise RuntimeError("local_gemma_no_loaded_model")


def _clean_streamed_prompt(text):
    text = str(text or "").strip()
    text = re.sub(r"^```(?:text|plaintext)?\s*|\s*```$", "", text, flags=re.I).strip()
    text = re.sub(r"^(?:prompt|replacement prompt)\s*:\s*", "", text, flags=re.I).strip()
    return text


def stream_prompt_regeneration(handler, wid, shot_id, data):
    """Stream a replacement prompt and persist it without changing the shot refs."""
    w, review = _review_rows_for(wid)
    if not w:
        raise RuntimeError("workflow_not_found")
    rows = review.get("shots") or []
    row = next((x for x in rows if isinstance(x, dict) and str(x.get("id")) == str(shot_id)), None)
    if row is None:
        try:
            row = rows[int(data.get("index"))]
        except (ValueError, TypeError, IndexError):
            row = None
    if not isinstance(row, dict):
        raise RuntimeError("shot_not_found")
    narration = str(data.get("narration") or row.get("narration") or "").strip()
    scene = str(data.get("scene") or row.get("scene") or "").strip()
    chapter = str(data.get("chapter_title") or row.get("chapter_title") or "").strip()
    current = str(data.get("prompt") or row.get("prompt") or "").strip()
    context = (f"Narration: {narration}\nScene: {scene}\n"
               f"Chapter card title: {chapter}\nCurrent prompt: {current}\n"
               f"Reference files remain unchanged: {json.dumps(row.get('refs') or [], ensure_ascii=False)}")
    system = ("You rewrite one cinematic image-generation prompt for an existing "
              "documentary shot. Return ONLY the replacement prompt, with no labels, "
              "markdown, explanation, narration, or JSON. Preserve the shot's actual "
              "story context and chapter title. Change only visual prompt wording. "
              "Do not invent a different subject, do not add text or watermarks, and "
              "do not describe or change the reference files. Keep it production-ready "
              "for the pipeline's selected image backend.")
    user = str(data.get("instruction") or "Improve this shot prompt while staying faithful to the narration and scene.")
    payload = {"model": _local_model(data.get("model")),
               "messages": [{"role": "system", "content": system},
                            {"role": "user", "content": f"{user}\n\n{context}"}],
               "temperature": 0.7, "max_tokens": 600, "stream": True}
    req = urllib.request.Request(_LOCAL_CHAT_URL,
                                 json.dumps(payload).encode("utf-8"),
                                 {"Content-Type": "application/json"})
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
    handler.send_header("Connection", "close")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()
    handler.close_connection = True
    def emit(obj):
        handler.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))
        handler.wfile.flush()
    emitted = []
    try:
        emit({"type": "start", "shot_id": str(shot_id)})
        with urllib.request.urlopen(req, timeout=420) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    break
                try:
                    obj = json.loads(chunk)
                except json.JSONDecodeError:
                    continue
                delta = ((obj.get("choices") or [{}])[0].get("delta") or {}).get("content")
                if delta:
                    emitted.append(str(delta))
                    emit({"type": "token", "token": str(delta), "text": "".join(emitted)})
        new_prompt = _clean_streamed_prompt("".join(emitted))
        if not new_prompt:
            raise RuntimeError("lm_studio_empty_prompt")
        row["prompt"] = new_prompt
        row["review_prompt"] = new_prompt
        row["prompt_source"] = "lm-studio-regenerated"
        row["user_modified"] = True
        row["review_touched"] = True
        review["updated_at"] = now()
        path = Path(str(w.get("shot_review_file") or ""))
        if not path.is_file():
            path = ROOT / ".workflow_shot_reviews" / f"{safe_id(wid)}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(review, indent=2, ensure_ascii=False), encoding="utf-8")
        with LOCK:
            current_w = workflow_state(wid)
            if current_w:
                current_w["shot_review"] = review
                current_w["shot_review_file"] = str(path)
                save_workflows()
        emit({"type": "done", "shot_id": str(shot_id), "prompt": new_prompt})
    except Exception as exc:
        try:
            emit({"type": "error", "error": str(exc)})
        except Exception:
            pass


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control","no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma","no-cache")
        super().end_headers()
    def __init__(self,*a,**kw):super().__init__(*a,directory=str(ROOT),**kw)
    def log_message(self, fmt,*args): pass
    def do_GET(self):
        u=urllib.parse.urlparse(self.path)
        if u.path == "/api/settings":
            settings=load_settings()
            models={"codex":["gpt-5.6-luna","gpt-5.5","gpt-5.4","gpt-5.3","gpt-5.2","gpt-5"],"bonsai":["bonsai-27b-q1_0"],"local":[]}
            try:
                req=urllib.request.Request(_LOCAL_MODELS_URL)
                with urllib.request.urlopen(req,timeout=4) as r:
                    models["local"]=[str(x.get("id")) for x in json.loads(r.read()).get("data",[]) if x.get("id")]
            except Exception: pass
            return json_response(self,200,{"settings":settings,"models":models})
        if u.path=="/api/health":return json_response(self,200,{"ok":True,"services":service_status(),"youtube":auth_states()})
        if u.path=="/api/auth/status":return json_response(self,200,{"channels":[{"id":k,**v,"auth":auth_state(k)} for k,v in CHANNELS.items()]})
        if u.path=="/api/dashboard":
            live_refresh=urllib.parse.parse_qs(u.query).get("refresh",["0"])[0] == "1"
            if not live_refresh:
                try:
                    cached=json.loads(DASHBOARD_CACHE_PATH.read_text(encoding="utf-8"))
                    return json_response(self,200,cached)
                except Exception:
                    pass
            stats={}
            counts={}
            for ch in CHANNELS:
                try: counts[ch]=sum(1 for p in ep_dirs() if scan_episode(p).get("channel")==ch)
                except Exception: counts[ch]=0
            def fetch_one(item):
                channel,cfg=item; count=counts.get(channel,0); astate=auth_state(channel)
                if not live_refresh or astate.get("status")!="connected": return channel,{"label":cfg["label"],"episodes":count,"shorts":0,"ok":False,"status":"auth_required"}
                try: live=auth_call(channel,"stats")
                except Exception as exc: live={"ok":False,"status":"error","error":str(exc)}
                return channel,{"label":cfg["label"],"episodes":live.get("episodes",count),"shorts":live.get("shorts",0),**live}
            with ThreadPoolExecutor(max_workers=len(CHANNELS)) as pool:
                for channel,box in pool.map(fetch_one, CHANNELS.items()): stats[channel]=box
            result={"channels":stats,"workflows":[w for w in WORKFLOWS.values() if w.get("pipeline") in PIPELINES]}
            try:
                tmp=DASHBOARD_CACHE_PATH.with_suffix('.tmp'); tmp.write_text(json.dumps(result,ensure_ascii=False),encoding="utf-8"); tmp.replace(DASHBOARD_CACHE_PATH)
            except Exception: pass
            return json_response(self,200,result)
        if u.path=="/api/pipelines":
            pipes={k:{key:(str(val) if isinstance(val,Path) else val) for key,val in {**v,"script":str(v["script"]),"setup_schema":setup_schema_for(k,SETUP_SCHEMAS.get(k,{}))}.items()} for k,v in PIPELINES.items()}
            return json_response(self,200,{"pipelines":pipes,"channels":CHANNELS,"setup_schemas":SETUP_SCHEMAS,"consciousness_protocol_series":{k:{"label":v.get("label"),"voice":v.get("voice"),"visual_style":v.get("visual_style"),"music_style":v.get("music_style")} for k,v in CP_SERIES.items()}})
        if u.path=="/api/workflows": return json_response(self,200,{"workflows":list(WORKFLOWS.values())})
        if u.path=="/api/queue":
            queued=sorted((w for w in WORKFLOWS.values() if w.get("stage")=="queued"),key=lambda w:w.get("queued_at",w.get("created_at","")))
            # Uploading is intentionally excluded: rendering has completed, so the next
            # queued generation may start while YouTube upload continues.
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
                # Only root-level .resume_state*.json files are valid Resume entries.
                # Batch/framework artifacts are not separate resume pipelines.
            return json_response(self,200,{"resumable":items})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/events"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            q=urllib.parse.parse_qs(u.query); events=load_workflow_events(w)
            try: since=max(0,int(q.get("since",[0])[0] or 0))
            except (TypeError,ValueError): since=0
            return json_response(self,200,{"workflow_id":wid,"events":events[since:],"next_since":len(events)})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/shot-review/status"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            status=review_preparation_status(wid)
            review_path=Path(str(w.get("shot_review_file") or ""))
            if status.get("status")=="ready" and review_path.is_file():
                status["shot_count"]=len((load_json(review_path,{}) or {}).get("shots",[]))
            return json_response(self,200,{"workflow_id":wid,**status})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/shot-review"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            shots=_shot_review(w); assets=_asset_library(w)
            return json_response(self,200,{"workflow_id":wid,"shots":shots,"assets":assets,"editable":w.get("stage") in ("setup","selected","shot-review","waiting")})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/resume-check"):
            wid=safe_id(u.path.split('/')[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            states=_infer_resume_task_states(w)
            done,total,progress=_resume_progress(w.get("pipeline",""),states)
            return json_response(self,200,{"workflow_id":wid,"pipeline":w.get("pipeline"),"task_states":states,"completed":done,"total":total,"progress":progress})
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
        if u.path.startswith("/api/episode/") and u.path.endswith("/publish-state"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            return json_response(self,200,{"episode":ident,**load_json(p/"publishing"/"publish_state.json",{"state":"not_started"})})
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
            labels={"split-node":["Split Node Episodes","Split Node Shorts"],"crayon-diet":["Crayon Diet","Crayon Lore"],"consciousness-protocol":["Consciousness Protocol"]}.get(channel,[])
            try:
                live=playlist_call(channel)
            except Exception: live={"ok":False,"playlists":[]}
            if live.get("ok") and live.get("playlists"):
                return json_response(self,200,{"channel":channel,**live,"api_supported":True})
            return json_response(self,200,{"channel":channel,"playlists":[{"id":"manual:"+re.sub(r'[^a-z0-9]+','-',x.lower()).strip('-'),"title":x,"source":"local-pipeline-default","manual":True} for x in labels],"api_supported":False,"fallback_reason":live.get("status","oauth_unavailable")})
        if u.path.startswith("/api/asset-generation/"):
            gid=safe_id(u.path.rsplit('/',1)[-1]); return json_response(self,200,ASSET_GENERATIONS.get(gid,{"error":"generation_not_found"}))
        if u.path == "/api/assets":
            q=urllib.parse.parse_qs(u.query); pipe=safe_id(q.get("pipeline",[""])[0]) if q.get("pipeline") else ""
            query=str(q.get("q",[""])[0]).strip().lower()
            rows=_asset_library({"pipeline":pipe} if pipe else {})
            if query: rows=[a for a in rows if query in (a["name"]+' '+a["relative"]+' '+a["category"]+' '+a["pipeline"]).lower()]
            folders={p:{"label":PIPELINES[p]["label"],"categories":sorted({a["category"] for a in rows if a["pipeline"]==p})} for p in PIPELINES if not pipe or p==pipe}
            return json_response(self,200,{"assets":rows,"folders":folders,"pipelines":[{"id":p,"label":cfg["label"],"categories":ASSET_BUCKETS.get(p,[])} for p,cfg in PIPELINES.items()]})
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
        if u.path == "/api/settings":
            settings=save_settings(data.get("settings",data))
            return json_response(self,200,{"ok":True,"settings":settings})
        if u.path == "/api/chat/tts":
            try:
                text=str(data.get("text","")).strip()
                if not text:return json_response(self,400,{"error":"text_required"})
                voice=ROOT/"Crayon Lore"/"voice_refs"/"crayon_narrator.wav"
                boundary="----SystemBreakersTTS"+uuid.uuid4().hex
                parts=[]
                def field(name,value): return (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n").encode()
                parts.append(field("text",text))
                parts.append(field("voice_url","marius"))
                if voice.is_file(): parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"voice_wav\"; filename=\"crayon_narrator.wav\"\r\nContent-Type: audio/wav\r\n\r\n").encode()+voice.read_bytes()+b"\r\n")
                payload=b"".join(parts)+f"--{boundary}--\r\n".encode()
                req=urllib.request.Request("http://127.0.0.1:8769/tts",data=payload,headers={"Content-Type":f"multipart/form-data; boundary={boundary}"})
                with urllib.request.urlopen(req,timeout=90) as r: raw=r.read(); ctype=r.headers.get("Content-Type","audio/wav")
                self.send_response(200);self.send_header("Content-Type",ctype);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw);return
            except Exception as exc:return json_response(self,502,{"ok":False,"error":"pockettts_unavailable","detail":str(exc)})
        if u.path == "/api/chat":
            message=str(data.get("message","")).strip()
            history=data.get("history") if isinstance(data.get("history"),list) else []
            if not message:return json_response(self,400,{"error":"message_required"})
            try:
                cached=load_json(DASHBOARD_CACHE_PATH,{})
                context={"dashboard":cached,"workflows":list(WORKFLOWS.values()),"pipelines":list(PIPELINES.keys())}
                system=("You are the System Breakers channel and production assistant. For channel questions, speak naturally in plain conversational sentences. Use channel names and relevant stats only. Never mention channel IDs, UUIDs, internal keys, database fields, markdown, tables, headings, bullets, hashtags, asterisks, or formatting symbols. Do not use bold or #. Present data as human-readable sentences, for example: 'Split Node has 12 published episodes and 3 drafts.' Answer only from verified context. If data is missing, say that plainly. Never invent data.\nVERIFIED CONTEXT:\n"+json.dumps(context,ensure_ascii=False,default=str)[:50000])
                msgs=[{"role":"system","content":system}]+[x for x in history[-15:] if isinstance(x,dict) and x.get("role") in ("user","assistant")]+[{"role":"user","content":message}]
                req=urllib.request.Request(_LOCAL_CHAT_URL,data=json.dumps({"messages":msgs,"temperature":0.2,"max_tokens":700}).encode(),headers={"Content-Type":"application/json"})
                with urllib.request.urlopen(req,timeout=45) as r: result=json.loads(r.read())
                answer=str(result.get("choices",[{}])[0].get("message",{}).get("content","")).strip()
                if not answer: raise RuntimeError("empty_model_response")
                return json_response(self,200,{"ok":True,"answer":answer,"context_sources":{"dashboard":True,"workflows":len(WORKFLOWS)}})
            except Exception as exc:return json_response(self,502,{"ok":False,"error":"chat_backend_unavailable","detail":str(exc)})
        if u.path == "/api/asset-library/generate":
            pipe=safe_id(data.get('pipeline','')); category=str(data.get('category','cast_refs')).strip().replace('\\','/').strip('/')
            prompt=str(data.get('prompt','')).strip()
            if not prompt:return json_response(self,400,{"error":"prompt_required"})
            try:return json_response(self,202,_start_asset_generation(pipe,category,prompt,data.get('refs') or [],data.get('name','')))
            except ValueError as e:return json_response(self,400,{"error":str(e)})
        if u.path == "/api/asset-library/upload":
            pipe=safe_id(data.get('pipeline','')); category=str(data.get('category','cast_refs')).replace('\\','/').strip('/')
            name=re.sub(r'[^A-Za-z0-9._-]+','_',str(data.get('name','asset.png'))).strip('.') or 'asset.png'
            raw=str(data.get('data','')); raw=raw.split(',',1)[-1] if ',' in raw else raw
            if pipe not in PIPELINES or not raw:return json_response(self,400,{"error":"pipeline_and_data_required"})
            root=Path(PIPELINES[pipe]['root']).resolve(); target=(root/category/name).resolve()
            if root not in target.parents:return json_response(self,400,{"error":"invalid_asset_folder"})
            target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(base64.b64decode(raw)); return json_response(self,201,{"ok":True,"pipeline":pipe,"category":category,"name":name,"path":str(target)})
        if u.path == "/api/ideas":
            mode=str(data.get("source_mode","rss")).lower(); articles=discover_articles(RSS_DEFAULTS) if mode=="rss" else []
            pipeline=str(data.get("pipeline","split-node")); ideas=generate_llm_ideas(str(data.get("topic") or data.get("source_value") or ""),articles,int(data.get("count",1) or 1),pipeline,mode,data.get("series"))
            result={"ok":True,"articles":articles,"ideas":ideas}
            if pipeline=="deep-space-social-club" and DSSC_TITLE_RESEARCH is not None:
                try: result["title_style_research"]=DSSC_TITLE_RESEARCH.research_summary(DSSC_TITLE_RESEARCH.refresh_research())
                except Exception: result["title_style_research"]={"status":"unavailable"}
            return json_response(self,200,result)

        if u.path == "/api/notifications/clear":
            p=ROOT/"control_notifications.jsonl"
            try:
                if p.exists(): p.write_text("",encoding="utf-8")
                return json_response(self,200,{"ok":True,"notifications":[]})
            except OSError:
                return json_response(self,500,{"ok":False,"error":"notifications_clear_failed"})
        if u.path == "/api/resume/delete":
            raw_path = str(data.get("path", "")).strip()
            pipeline_id=safe_id(data.get("pipeline", ""))
            resume_id=str(data.get("resume_id", "")).strip()
            if pipeline_id in PIPELINES and resume_id.startswith(".resume_state"):
                candidate=Path(PIPELINES[pipeline_id].get("root",ROOT)).resolve()/(resume_id if resume_id.endswith(".json") else resume_id+".json")
                if candidate.is_file() or not raw_path:
                    raw_path=str(candidate)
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
            if m_state and any(os.path.normcase(str(target.parent))==os.path.normcase(str(pr)) for pr in pipeline_roots):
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
            if episode_pipeline(p)=="deep-space-social-club":
                payload=dssc_upload_preflight(p,bool(data.get("approval"))); return json_response(self,200,{"ok":payload["upload_state"]=="ready",**payload})
            md=load_json(metadata_path(p), {})
            video=next((x for x in (p/"video").glob("*.mp4") if x.is_file() and x.stat().st_size>5000),None) if (p/"video").is_dir() else None
            checks={"metadata":bool(str(md.get("title","")).strip() and str(md.get("description","")).strip()),"media":bool(video),"thumbnail":bool(md.get("thumbnail_path") and Path(str(md["thumbnail_path"])).is_file()),"approval":bool(data.get("approval"))}; blockers=[k for k,v in checks.items() if not v]; state="ready" if not blockers else "blocked"; payload={"upload_state":state,"checks":checks,"blockers":blockers,"updated_at":now()};
            p.joinpath("metadata").mkdir(exist_ok=True); p.joinpath("metadata","upload_preflight.json").write_text(json.dumps(payload,indent=2),encoding="utf-8"); log_event(p,"upload_preflight",state=state,blockers=blockers); return json_response(self,200,{"ok":not blockers,**payload})
        if u.path.startswith("/api/episode/") and u.path.endswith("/publish"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            if episode_pipeline(p)!="deep-space-social-club":return json_response(self,400,{"error":"dssc_only"})
            if data.get("approval") is not True:return json_response(self,400,{"error":"explicit_approval_required"})
            payload=dssc_upload_preflight(p,True)
            if payload["upload_state"]!="ready":return json_response(self,409,{"error":"upload_preflight_failed",**payload})
            state=load_json(p/"publishing"/"publish_state.json",{})
            if state.get("state") in ("running","uploading","thumbnail","captions","announcing"):return json_response(self,409,{"error":"publish_already_running",**state})
            pub=p/"publishing"; pub.mkdir(exist_ok=True); log_path=pub/"publish.log"
            fh=log_path.open("a",encoding="utf-8"); proc=subprocess.Popen([sys.executable,str(ROOT/"Deep Space Social Club"/"dssc_publish.py"),"--episode",str(p)],cwd=str(ROOT/"Deep Space Social Club"),stdout=fh,stderr=subprocess.STDOUT)
            (pub/"publish_process.json").write_text(json.dumps({"pid":proc.pid,"started_at":now()},indent=2)+"\n",encoding="utf-8")
            log_event(p,"publish_started",pid=proc.pid); return json_response(self,202,{"ok":True,"state":"queued","pid":proc.pid,"episode":ident})
        if u.path.startswith("/api/episode/") and u.path.endswith("/metadata"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            p.joinpath("metadata").mkdir(exist_ok=True); target=metadata_path(p); old=load_json(target,{})
            if episode_pipeline(p)=="deep-space-social-club":
                contract_path=p/"episode.json"; contract=load_json(contract_path,{})
                expected=(contract.get("mix") or {}).get("chapters") or []
                merged={**old,**data}
                incoming=merged.get("chapters")
                if isinstance(incoming,list) and all(isinstance(x,dict) for x in incoming):
                    if len(incoming)!=len(expected) or any((x.get("timestamp"),x.get("title"))!=(y.get("timestamp"),y.get("title")) for x,y in zip(incoming,expected)):
                        return json_response(self,422,{"error":"canonical_chapters_are_read_only"})
                    merged["chapters"]=expected
                else: merged["chapters"]=expected
                merged.update({"updated_at":now(),"source":"user"}); target.write_text(json.dumps(merged,indent=2,ensure_ascii=False),encoding="utf-8")
                contract["metadata"]=merged; contract["updated_at"]=now(); contract_path.write_text(json.dumps(contract,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
                log_event(p,"metadata_saved",fields=list(data)); return json_response(self,200,{"ok":True,"metadata":merged})
            merged={**old,**data,"updated_at":now(),"source":"user"}; target.write_text(json.dumps(merged,indent=2,ensure_ascii=False),encoding="utf-8")
            log_event(p,"metadata_saved",fields=list(data)); return json_response(self,200,{"ok":True,"metadata":merged})
        if u.path.startswith("/api/episode/") and u.path.endswith("/fix-chapters"):
            ident=safe_id(u.path.split("/")[-2]); p=next((x for x in ep_dirs() if x.name==ident),None)
            if not p:return json_response(self,404,{"error":"not_found"})
            chapters, source=chapter_source(p)
            if not chapters:return json_response(self,409,{"error":"chapter_source_unavailable","message":"No pipeline-produced chapter file was found; user text was not changed."})
            target=metadata_path(p); old=load_json(target,{})
            desc=str(old.get("description", "")); merged={**old,"description":replace_chapter_block(desc,chapters),"chapter_source":source,"updated_at":now(),"source":"chapter-fix"}
            target.parent.mkdir(exist_ok=True); target.write_text(json.dumps(merged,indent=2),encoding="utf-8")
            if episode_pipeline(p)=="deep-space-social-club":
                contract_path=p/"episode.json"; contract=load_json(contract_path,{})
                contract["metadata"]={**(contract.get("metadata") or {}),**merged}; contract["updated_at"]=now(); contract_path.write_text(json.dumps(contract,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
            log_event(p,"chapters_fixed",source=source)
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
                req=urllib.request.Request(_LOCAL_CHAT_URL,json.dumps({'model':data.get('model','local-model'),'messages':[{'role':'user','content':prompt}],'temperature':0.7}).encode(),{'Content-Type':'application/json'})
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
                code=data.get("code") or data.get("auth_code") or data.get("authorization_code") or ""
                if action=="exchange" and not str(code).strip():return json_response(self,400,{"error":"code_required"})
                result=auth_call(channel,action,code); update_auth_state(channel,result)
                if action in ("verify","exchange") and not result.get("ok"): notification_log("youtube_auth_failed",channel=channel,status=result.get("status","failed"))
                return json_response(self,200,result)
            except Exception as exc:return json_response(self,502,{"ok":False,"status":"auth_failed","error_type":type(exc).__name__,"error":str(exc)})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/shot-review/prepare"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            if str(w.get("pipeline")) not in REVIEW_PIPELINES:
                return json_response(self,400,{"error":"shot_review_not_supported","pipeline":w.get("pipeline")})
            status=start_review_preparation(wid)
            return json_response(self,202,{"ok":True,"workflow_id":wid,**status})
        if u.path.startswith("/api/workflow/") and "/shot/" in u.path and u.path.endswith("/regenerate-prompt"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); shot_id=urllib.parse.unquote(parts[5]) if len(parts)>5 else ""
            try:
                return stream_prompt_regeneration(self,wid,shot_id,data)
            except Exception as exc:
                return json_response(self,502,{"ok":False,"error":"prompt_regeneration_failed","detail":str(exc)})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/shot-review"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            if w.get("stage") not in ("setup","selected","shot-review","waiting","paused"):
                return json_response(self,409,{"error":"shot_review_locked","message":"Shot references can only be edited before image generation starts."})
            shots=data.get("shots")
            if not isinstance(shots,list): return json_response(self,400,{"error":"shots_array_required"})
            review_payload={"version":2,"status":"reviewed","pipeline":w.get("pipeline"),"updated_at":now(),"approved":bool(data.get("approved")),"shots":shots}
            w["shot_review"]=review_payload
            if data.get("approved"):
                w.setdefault("review_gate",{}).update({"type":"image-refs","status":"approved","unlimited":True,"approved_at":now()})
            review_dir=ROOT/".workflow_shot_reviews"; review_dir.mkdir(exist_ok=True)
            review_path=review_dir/(wid+".json"); review_path.write_text(json.dumps(w["shot_review"],indent=2,ensure_ascii=False),encoding="utf-8")
            w["shot_review_file"]=str(review_path)
            w["stage"]="shot-review" if not data.get("approved") else "selected"
            workflow_event(w,"shot_review_saved",shot_count=len(shots),approved=bool(data.get("approved")))
            w.setdefault("logs",[]).append({"time":now(),"message":f"Shot reference review saved for {len(shots)} shots."})
            save_workflows(); return json_response(self,200,{"ok":True,"workflow":w,"review":w["shot_review"]})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/review-gate"):
            wid=safe_id(u.path.split('/')[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            action=str(data.get('action','continue')).lower()
            gate=w.get('review_gate') or {}
            resumable_setup=_workflow_is_resume(w) and w.get('stage') in ('setup','selected','shot-review','paused')
            if w.get('stage') not in ('waiting','paused','setup','selected','shot-review') or (not gate and not resumable_setup):
                return json_response(self,409,{"error":"review_gate_not_available","stage":w.get('stage')})
            gate=w.setdefault('review_gate',{})
            gate.setdefault('type','image-refs')
            if action=='edit':
                gate.update({'unlimited':True,'status':'editing','updated_at':now()})
                w.setdefault('logs',[]).append({'time':now(),'message':'Image-reference review switched to unlimited edit mode.'})
                save_workflows(); return json_response(self,200,{"ok":True,"workflow":w})
            if action not in ('continue','skip'):
                return json_response(self,400,{"error":"invalid_review_gate_action"})
            gate.update({'status':'skipped' if action=='skip' else 'continued','updated_at':now()})
            pid=w.get('pid')
            if pid and pid_alive(pid):
                if not control_pid(pid,'resume'):
                    return json_response(self,409,{"error":"worker_resume_failed","pid":pid})
                w['stage']='running'; w.setdefault('logs',[]).append({'time':now(),'message':'Image-reference review completed. Continuing pipeline.'}); save_workflows(); return json_response(self,200,{"ok":True,"workflow":w,"resumed":True})
            if _workflow_is_resume(w):
                w['stage']='paused'; w.setdefault('logs',[]).append({'time':now(),'message':'Image-reference review skipped. Saved-state resume will be launched.'}); save_workflows(); return json_response(self,200,{"ok":True,"workflow":w,"needs_resume_launch":True})
            return json_response(self,409,{"error":"worker_not_running","message":"The paused worker is no longer running; use Resume Setup to relaunch saved state."})
        if u.path.startswith("/api/workflow/") and u.path.endswith("/confirm"):
            parts=u.path.split("/"); wid=safe_id(parts[3]); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            action=safe_id(data.get("action","")); allowed=("production","sandbox","regenerate","upload","delete","stop")
            if action not in allowed or data.get("confirm") is not True:return json_response(self,400,{"error":"explicit_confirmation_required","allowed_actions":allowed})
            w.setdefault("confirmations",{})[action]={"time":now(),"scope":data.get("scope","")}
            workflow_event(w,"action_confirmed",action=action,scope=data.get("scope","")); save_workflows()
            return json_response(self,200,{"ok":True,"workflow":w})
        if u.path=="/api/workflow/resume":
            source_id=safe_id(data.get("workflow_id", "")); source=WORKFLOWS.get(source_id) if source_id else None
            pipe=safe_id(data.get("pipeline", "") or (source or {}).get("pipeline", "") or "crayon-lore")
            cfg=PIPELINES.get(pipe)
            if not cfg:return json_response(self,400,{"error":"unknown_pipeline"})
            vals=dict((source or {}).get("values") or {})
            vals.update(data.get("values") or {})
            raw_path=str(data.get("resume_disk_state") or vals.get("resume_disk_state") or (source or {}).get("resume_state") or "").strip()
            ep_raw=data.get("episode_num") or vals.get("episode_num") or vals.get("episode") or (source or {}).get("resume_episode")
            try: ep=int(ep_raw) if ep_raw not in (None,"") else 0
            except (TypeError,ValueError): ep=0
            if raw_path: path=Path(raw_path)
            else:
                path=Path()
                if ep:
                    choices=[Path(cfg["root"])/f".resume_state.ep{ep:03d}.json",Path(cfg["root"])/f".resume_state{ep:03d}.json",Path(cfg["root"])/".resume_state.json"]
                    path=next((x for x in choices if x.is_file()),Path(cfg["root"])/f".resume_state.ep{ep:03d}.json")
            if not path.is_file():return json_response(self,404,{"error":"resume_state_not_found","pipeline":pipe,"episode_num":ep})
            try: st=json.loads(path.read_text(encoding="utf-8"))
            except Exception:return json_response(self,500,{"error":"resume_state_invalid","path":str(path)})
            if not ep:
                try: ep=int(st.get("episode_num") or 0)
                except (TypeError,ValueError): ep=0
            regen=dict(data.get("regenerate") or data.get("regen_options") or vals.get("regen_options") or {})
            _regen_alias={"shot-list":"shot_list","story-bible":"story_bible","scene-board":"scene_board","chapter-cards":"chapter_cards","chapter-card-parallax":"chapter_card_parallax","video":"video_render","render":"video_render"}
            regen={_regen_alias.get(str(k),str(k)):bool(v) for k,v in regen.items()}
            dep={"script":"story_bible","story_bible":"shot_list","shot_list":"tts","tts":"images","images":"parallax","parallax":"video_render","chapter_cards":"chapter_card_parallax","chapter_card_parallax":"video_render","music":"video_render"}
            changed=True
            while changed:
                changed=False
                for src,dst in dep.items():
                    if regen.get(src) and not regen.get(dst):regen[dst]=True;changed=True
            if regen.get("shot_list"):regen.update({"scene_board":True,"tts":True,"images":True,"parallax":True,"video_render":True})
            if regen.get("scene_board"):regen.update({"tts":True,"images":True,"parallax":True,"video_render":True})
            if regen.get("tts"):regen.update({"images":True,"parallax":True,"video_render":True})
            if regen.get("images"):regen.update({"parallax":True,"video_render":True})
            if regen.get("parallax") or regen.get("music") or regen.get("chapter_card_parallax"):regen["video_render"]=True
            vals.update({"episode_num":ep,"resume_disk_state":str(path),"resume_from_task":"saved-state","regen_options":regen})
            if pipe=="crayon-lore":vals.update({"story_source":"file","story_value":vals.get("story_value") or st.get("article_url","") or st.get("topic","")})
            vals["regen_shots"]="yes" if regen.get("images") else vals.get("regen_shots","no")
            vals["regen_chapters"]="yes" if regen.get("chapter_cards") else vals.get("regen_chapters","no")
            wid=uuid.uuid4().hex
            w={"id":wid,"pipeline":pipe,"values":vals,"resume_episode":ep,"resume_state":str(path),"stage":"setup","progress":0,"logs":[{"time":now(),"message":f"Resume prepared for {cfg['label']} Episode #{ep:03d} from {path.name}."}],"articles":[],"ideas":[],"selected_article":None,"selected_idea":None,"task_states":{},"task_outputs":{},"created_at":now(),"resume_origin_workflow_id":source_id}
            if source and source.get("shot_review_file"):w["shot_review_file"]=source["shot_review_file"]
            w["task_states"]=_infer_resume_task_states(w)
            _done,_total,w["progress"]=_resume_progress(pipe,w["task_states"])
            w["resume_detected"]={"completed":_done,"total":_total,"progress":w["progress"]}
            WORKFLOWS[wid]=w;save_workflows();return json_response(self,201,w)
        if u.path.startswith("/api/dss/regenerate"):
            if data.get("pipeline") != "deep-space-social-club": return json_response(self,400,{"error":"dss_only"})
            root=Path(data.get("episode_root", "")); idx=data.get("indices") or []
            if not root.is_dir() or not idx:return json_response(self,400,{"error":"episode_root_and_indices_required"})
            script=ROOT/"Deep Space Social Club"/"dss_pipeline.py"; py=sys.executable
            cmd=[py,str(script),"--title",data.get("title",root.name),"--root",str(root.parent),"--regenerate-list",",".join(str(int(x)) for x in idx)]
            env=os.environ.copy(); env["ARIA_SERVER_REQUIRED"]="1"; env.setdefault("ARIA_SERVER_URL","http://127.0.0.1:8321")
            proc=subprocess.Popen(cmd,cwd=str(script.parent),env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0))
            return json_response(self,202,{"ok":True,"pid":proc.pid,"indices":idx})
        if u.path.startswith("/api/workflow/") and u.path.count("/")==3 and u.path!="/api/workflow/start" and u.path!="/api/workflow/resume":
            wid=safe_id(u.path.split("/")[3]); action=safe_id(data.get("action", "")); w=workflow_state(wid)
            if not w:return json_response(self,404,{"error":"workflow_not_found"})
            if action not in ("pause","resume","stop","delete","cancel","retry"):return json_response(self,400,{"error":"invalid_action"})
            if action=="retry":
                if w.get("stage") not in ("failed","stopped","cancelled"):return json_response(self,409,{"error":"only_failed_workflows_can_be_retried"})
                w["stage"]="queued"; w["queued_at"]=now(); w["retry_count"]=int(w.get("retry_count",0))+1; w["error"]=""; w.setdefault("logs",[]).append({"time":now(),"message":f"Retry {w['retry_count']} queued in FIFO order."}); workflow_event(w,"generation_retry_queued",retry_count=w["retry_count"]); save_workflows(); return json_response(self,200,w)
            if action=="stop":
                if not w.get("pid") or not pid_alive(w.get("pid")):
                    w["stage"]="stopped"; w["error"]=""; w.setdefault("logs",[]).append({"time":now(),"message":"Workflow marked stopped; worker was not running."}); save_workflows(); return json_response(self,200,w)
                if not control_pid(w.get("pid"),"stop"):return json_response(self,409,{"error":"process_control_failed","action":"stop"})
                w["stage"]="stopped"; w.setdefault("logs",[]).append({"time":now(),"message":"Workflow stop requested."}); save_workflows(); return json_response(self,200,w)
            if action=="cancel":
                if w.get("stage")!="queued":return json_response(self,409,{"error":"only_queued_workflows_can_be_cancelled"})
                w["stage"]="cancelled"; w["cancelled_at"]=now(); w.setdefault("logs",[]).append({"time":now(),"message":"Removed from the generation queue before pipeline start."}); workflow_event(w,"generation_cancelled"); save_workflows(); return json_response(self,200,w)
            if action=="delete":
                if w.get("pid"): control_pid(w.get("pid"),"stop")
                WORKFLOWS.pop(wid,None); save_workflows(); return json_response(self,200,{"ok":True,"deleted":True,"workflow_id":wid})
            if action=="pause":
                _kill_aria_executable()
                w.setdefault("logs",[]).append({"time":now(),"message":"ARIA executable terminated for paused workflow."})
            if not control_pid(w.get("pid"),action if action!="stop" else "stop"):
                if action=="resume" and _workflow_is_resume(w):
                    w["stage"]="paused"; w.setdefault("logs",[]).append({"time":now(),"message":"Stored worker PID unavailable; resume must relaunch from saved state."}); save_workflows(); return json_response(self,200,{"ok":True,"workflow":w,"needs_resume_launch":True})
                return json_response(self,409,{"error":"process_control_failed","action":action})
            w["stage"]={"pause":"paused","resume":"running","stop":"stopped"}[action]; w["logs"].append({"time":now(),"message":f"Workflow {action} requested."}); save_workflows(); return json_response(self,200,w)
        if u.path == "/api/workflow/start":
            pipe=safe_id(data.get("pipeline", "")); existing=workflow_state(safe_id(data.get("workflow_id", ""))) if data.get("workflow_id") else None
            if existing:
                return json_response(self,200,existing)
            schema=SETUP_SCHEMAS.get(pipe)
            if not schema:return json_response(self,400,{"error":"unknown_pipeline"})
            values=data.get("values") or {q["id"]:q.get("default","") for q in schema["questions"]}; is_disk_resume=bool(values.get("resume_disk_state")); missing=[] if is_disk_resume else [q["id"] for q in schema["questions"] if q.get("required") and not str(values.get(q["id"],"")).strip()]
            if missing:return json_response(self,400,{"error":"required_fields_missing","fields":missing})
            wid=uuid.uuid4().hex; w={"id":wid,"pipeline":pipe,"values":values,"article_paras":preview_story_paragraphs(values) if pipe=="crayon-lore" else [],"stage":"setup","progress":0,"logs":[{"time":now(),"message":"Production launch requested..."}],"articles":[],"ideas":[],"selected_article":None,"selected_idea":None,"task_states":_initial_task_states(pipe),"task_outputs":{},"created_at":now()}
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
            count=w["values"].get("idea_count",1)
            mode=str(w["values"].get("source_mode","rss")).lower()
            articles=w.get("articles",[]) if mode!="rss" else w.get("articles",[])
            ideas=generate_llm_ideas(topic,articles,count,w.get("pipeline",pipe),mode)
            if not ideas:
                if w.get("pipeline")=="consciousness-protocol":
                    fallback_topic=topic.strip() or "A guided journey into deep relaxation, sleep, and subconscious transformation"
                    ideas=[{"id":"cp-fallback-1","title":fallback_topic,"topic":fallback_topic,"score":10,"description":"A production-ready Consciousness Protocol episode idea generated from the configured channel brief."}]
                    w["logs"].append({"time":now(),"message":"LLM returned no ideas; using the configured Consciousness Protocol fallback idea."})
                else:
                    return json_response(self,503,{"error":"idea_generation_failed","message":"The local Gemma cpp server returned no valid ideas."})
            w.update({"stage":"ideas","progress":45,"ideas":ideas}); w["logs"].append({"time":now(),"message":f"LLM generated {len(ideas)} scored ideas. Production has not started."}); save_workflows(); return json_response(self,200,w)
        if u.path == "/api/dssc/regenerate":
            title=str(data.get("title","")).strip(); selected=data.get("tracks")
            if not title or not isinstance(selected,list) or not selected:return json_response(self,400,{"error":"title_and_tracks_required"})
            ep=ROOT/"Deep Space Social Club"/"episodes"/slug(title); manifest=ep/"tracks.json"
            if not manifest.is_file():return json_response(self,404,{"error":"track_manifest_not_found"})
            try: ids=sorted({int(x) for x in selected})
            except (TypeError,ValueError):return json_response(self,400,{"error":"invalid_track_ids"})
            state=load_json(manifest,{ }); known={int(t.get("index")) for t in state.get("tracks",[]) if str(t.get("index","")).isdigit()}
            if not set(ids)<=known:return json_response(self,400,{"error":"unknown_track_id"})
            cmd=[sys.executable,str(ROOT/"Deep Space Social Club"/"dss_pipeline.py"),"--title",title,"--regenerate-list",",".join(map(str,ids))]
            proc=subprocess.Popen(cmd,cwd=str(ROOT),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            return json_response(self,202,{"ok":True,"queued":ids,"pid":proc.pid,"message":"Regeneration queued; WAVs will be overwritten sequentially."})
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
            if (not is_resume and pipe in ("split-node","split-node-shorts","crayon-diet")
                    and source_mode in ("rss","fictional") and not selected_idea):
                return json_response(self,409,{"error":"idea_selection_required","message":"Generate and select an idea before production. Explicit manual/file/URL sources may run without an idea card.","pipeline":pipe})
            if not is_resume and generation_active(wid):
                if not wid:return json_response(self,400,{"error":"workflow_id_required_for_queue"})
                w=workflow_state(wid); w["stage"]="queued"; w["queued_at"]=now(); w.setdefault("logs",[]).append({"time":now(),"message":"Queued behind the active generation. FIFO order is preserved."}); workflow_event(w,"generation_queued",queue_position=sum(1 for x in WORKFLOWS.values() if x.get("stage")=="queued")+1); save_workflows()
                return json_response(self,202,{"ok":True,"status":"queued","workflow_id":wid,"queue_position":sum(1 for x in WORKFLOWS.values() if x.get("stage")=="queued")})
            if data.get("auth_preflight") is not True and not is_resume:return json_response(self,409,{"error":"auth_preflight_required","channel":cfg["channel"]})
            current=auth_state(cfg["channel"])
            auth_failed=False
            if not is_resume and str(run_values.get("run_mode", "production")).lower() != "sandbox" and current.get("status") not in ("connected",):
                try:
                    result=auth_call(cfg["channel"],"verify"); update_auth_state(cfg["channel"],result)
                    auth_failed=not result.get("ok")
                except Exception:
                    auth_failed=True
            if not cfg["script"].exists():return json_response(self,404,{"error":"script_not_found","path":str(cfg["script"])})
            run_env=os.environ.copy()
            run_env["PYTHONPATH"]=str(ROOT)+os.pathsep+run_env.get("PYTHONPATH","")
            # Webapp runs must use the real Pixabay bed path, never the test-suite
            # voice-only override. All pipeline copies share this cache.
            run_env.update({"MUSIC_BACKEND":"pixabay","PIXABAY_MUSIC_CACHE":str(ROOT/"pixabay music")})
            # Generation must never be blocked by YouTube auth. The upload stage
            # will retry/link auth as required; the browser is notified separately.
            # Five concurrent calls avoids saturating shared remote image capacity.
            run_env.update({"CODEX_IMAGE_TIMEOUT":"300","CODEX_FLUSH_WAIT":"30","IMAGE_CONCURRENCY":"5"})
            # Snapshot the selected LLM into this process environment. A running
            # workflow never reads the UI settings again, so hot-swaps affect only
            # the next generation.
            workflow_values=WORKFLOWS.get(safe_id(data.get("workflow_id","")),{}).get("values",{})
            settings=load_settings()
            provider=str(workflow_values.get("llm_provider") or settings["llm_provider"]).lower()
            model=str(workflow_values.get("llm_model") or settings["llm_models"].get(provider) or DEFAULT_SETTINGS["llm_models"][provider])
            run_env.update({"LLM_PROVIDER":provider,"LLM_MODEL":model,"SYSTEM_BREAKERS_LLM_PROVIDER":provider,"SYSTEM_BREAKERS_LLM_MODEL":model})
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
                    "LLM_PROVIDER":str(vals.get("llm_provider") or os.environ.get("SYSTEM_BREAKERS_LLM_PROVIDER") or "bonsai"),
                    "LLM_MODEL":str(vals.get("llm_model") or os.environ.get("SYSTEM_BREAKERS_LLM_MODEL") or "bonsai-27b-q1_0"),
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
                run_env["LLM_PROVIDER"]=str(vals.get("llm_provider") or os.environ.get("SYSTEM_BREAKERS_LLM_PROVIDER") or "bonsai")
                run_env["LLM_MODEL"]=str(vals.get("llm_model") or os.environ.get("SYSTEM_BREAKERS_LLM_MODEL") or "bonsai-27b-q1_0")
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
                if pipe=="split-node":
                    run_env.update({"IMAGE_BACKEND":str(vals.get("image_backend","codex")),"IMAGE_MODEL":"gpt-image-2" if str(vals.get("image_backend","codex"))=="codex" else str(vals.get("image_model","")),"VIDEO_BACKEND":str(vals.get("video_backend","local")),"STYLE":str(vals.get("style","arcane")),"WEB_VIDEO_LENGTH":str(vals.get("video_length","25")),"WEB_TOPIC":str(vals.get("topic", "")),"WEB_SOURCE_VALUE":str(vals.get("source_value", "")),"WEB_SOURCE_URL":str(vals.get("source_url", "")),"WEB_SELECTED_IDEA":str(vals.get("selected_idea", "")),"WEB_SOURCE_MODE":str(vals.get("source_mode","rss")),"WEB_RENDER_SHORTS":"1" if str(vals.get("render_shorts","no")).lower() in ("yes","y","1","true") else "0","WEB_SHORT_COUNT":str(max(0,int(vals.get("short_count",3) or 3))),"WEB_SHORTS_CHILD_PIPELINE":"1","WEB_SHORTS_UPLOAD_BLOCKED_UNTIL_PARENT":"1"})
                elif pipe=="split-node-shorts":
                    run_env.update({"IMAGE_BACKEND":str(vals.get("image_backend","higgsfield")),"VIDEO_BACKEND":str(vals.get("video_backend","higgsfield")),"WEB_TOPIC":str(vals.get("topic", "") or vals.get("source_value", "")),"WEB_SOURCE_MODE":str(vals.get("source_mode","rss")),"WEB_SOURCE_VALUE":str(vals.get("source_value", "")),"WEB_SELECTED_IDEA":str(vals.get("selected_idea", "")),"WEB_DURATION":str(vals.get("duration","60")),"TARGET_SECONDS":str(vals.get("duration","60")),"SHORTS_FROM_EPISODE":"0","YOUTUBE_UPLOAD_ENABLED":"1" if str(vals.get("upload_to_youtube","no")).lower() in ("yes","y","1","true") else "0","WEB_RSS_FEEDS":json.dumps(vals.get("rss_feeds",[]))})
                elif pipe=="crayon-diet":
                    run_env.update({"WEB_SUBJECT":str(vals.get("subject", "")),"WEB_TOPIC":str(vals.get("topic") or vals.get("subject", "")),"WEB_SOURCE_MODE":str(vals.get("source_mode","rss")),"WEB_SELECTED_IDEA":str(vals.get("selected_idea", "")),"WEB_SOURCE_VALUE":str(vals.get("source_value", "")),"WEB_SOURCE_URL":str(vals.get("source_url", "")),"WEB_MODE":str(vals.get("mode", "debate")),"WEB_ROUNDS":str(vals.get("rounds","12")),"WEB_EPISODE":str(vals.get("episode_num", "1")),"WEB_UPLOAD":"1" if str(vals.get("upload_to_youtube","yes")).lower() in ("yes","y","1","true") else "0","WEB_RSS_FEEDS":json.dumps(vals.get("rss_feeds",[]))})
                elif pipe=="consciousness-protocol":
                    run_env.update({"WEB_QUESTION":str(vals.get("question", "")),"WEB_MUSIC_MODE":str(vals.get("music_mode","both")),"WEB_THEME":str(vals.get("terminal_theme","")),"CP_SERIES":str(vals.get("series", "sleep-meditation"))})
            # Image/parallax changes invalidate every downstream render artifact.
            _regen_opts=vals.get("regen_options") or {}
            if any(_regen_opts.get(k) for k in ("images","parallax","video_render","chapter_cards","chapter_card_parallax","music")):
                run_env["REGEN_PARALLAX"]="1"
                run_env["REGEN_VIDEO"]="1"
                run_env["REGEN_CLIPS"]="1"
            # Final upload policy: apply after every pipeline-specific branch so
            # resume and fresh runs cannot accidentally re-enable YouTube upload.
            _upload_enabled = "1" if str(vals.get("upload_to_youtube", "yes")).lower() in ("yes", "y", "1", "true") else "0"
            run_env.update({"YOUTUBE_UPLOAD_ENABLED":_upload_enabled,"UPLOAD_TO_YOUTUBE":_upload_enabled,"WEB_UPLOAD_TO_YOUTUBE":_upload_enabled})
            if str(run_values.get("run_mode","production")).lower()=="sandbox":
                run_env.update({"SYSTEM_BREAKERS_SANDBOX":"1","WEB_SANDBOX":"1","YOUTUBE_UPLOAD_ENABLED":"0","UPLOAD_TO_YOUTUBE":"0","WEB_UPLOAD_TO_YOUTUBE":"0","DISCORD_ANNOUNCE":"0","DISCORD_ANNOUNCEMENT":"0"})
            review_file=resume_workflow.get("shot_review_file") if resume_workflow else ""
            if review_file and Path(review_file).is_file(): run_env["SYSTEM_BREAKERS_SHOT_REVIEW_FILE"]=str(review_file)
            # Pin announcement routing per pipeline so the webapp's parent
            # environment can never send an episode to another series' channels.
            _discord_routes={
                "split-node":"1532603687619264512,1532603486829547680",
                "crayon-diet":"1531987596698189904,1531988312024154245",
                "crayon-lore":"1532603687619264512,1532603486829547680",
                "consciousness-protocol":"1533409816775495810,1533409923491303514",
                "deep-space-social-club":"1542520521290162256,1542520389194875011",
            }
            if pipe in _discord_routes:
                run_env["DISCORD_ANNOUNCE_CHANNELS"]=_discord_routes[pipe]
                run_env["DISCORD_CHANNEL"]=""
            proc_cmd=[pipeline_python(),str(cfg["script"])]
            if pipe=="consciousness-protocol":
                cp_idea_path=ROOT/"Consciousness Protocol"/"ideas"/f"web_{wid or uuid.uuid4().hex[:8]}.json"
                cp_idea_path.parent.mkdir(parents=True,exist_ok=True)
                selected=vals.get("selected_idea","")
                try: selected_obj=json.loads(selected) if isinstance(selected,str) and selected.startswith("{") else {}
                except Exception: selected_obj={}
                cp_idea={"title":str(vals.get("topic") or selected_obj.get("title") or "Untitled Consciousness Protocol Journey"),"idea":str(vals.get("topic") or selected_obj.get("title") or "Untitled Consciousness Protocol Journey"),"hook":selected_obj.get("hook",""),"series":str(selected_obj.get("series") or vals.get("series") or "sleep-meditation"),"target_minutes":int(vals.get("video_length",120) or 120),"direction":selected_obj.get("hook","")}
                cp_idea_path.write_text(json.dumps(cp_idea,indent=2),encoding="utf-8")
                proc_cmd += ["all","--idea",str(cp_idea_path),"--episode",str(vals.get("episode", "1")),"--minutes",str(vals.get("video_length",120)),"--music-mode",str(vals.get("music_mode", "both"))]
                if vals.get("terminal_theme"): proc_cmd += ["--theme",str(vals["terminal_theme"])]
            if pipe=="deep-space-social-club":
                proc_cmd += ["--title",str(vals.get("title") or vals.get("topic") or "Deep Space Social Club Set"),"--genre",str(vals.get("genre") or ""),"--minutes",str(vals.get("video_length",60)),"--vj-query",str(vals.get("vj_query") or "vj loop"),"--mastering-reference",str(vals.get("mastering_reference") or "mastering_ref/5107882_Four Twenty_Original Mix.wav")]
                proc_cmd += ["--music-model",str(vals.get("music_generation_model") or "suno-v4.5all"),"--mastering-reference",str(vals.get("mastering_reference") or "mastering_ref/5107882_Four Twenty_Original Mix.wav"),"--use-rack4master",str(vals.get("use_rack4master") or "no")]
                proc_cmd += ["--mixing-style",str(vals.get("mixing_style") or "ffmpeg-crossfade")]
                if str(vals.get("mixing_style", "ffmpeg-crossfade")).lower() == "ai-mixing": proc_cmd.append("--ai-mixing")
                if vals.get("hero_path"): proc_cmd += ["--hero",str(vals["hero_path"])]
                run_env["YOUTUBE_CLIENT_SECRET"] = str(ROOT/"Deep Space Social Club"/"client_secret_345825215601-c5qbpoltsl12ogdlvf3e1h05j7416m0f.apps.googleusercontent.com.json")
            proc=subprocess.Popen(proc_cmd,cwd=str(cfg["script"].parent),env=run_env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0))
            PROCS[pipe]=proc.pid
            wid=safe_id(data.get("workflow_id")); w=workflow_state(wid) if wid else None
            if w:
                w.update({"stage":"running","progress":1,"pid":proc.pid,"started_at":now(),"python":pipeline_python(),"music_backend":"pixabay","pixabay_cache":str(ROOT/"pixabay music"),"upload_enabled":_upload_enabled == "1"}); w.setdefault("logs",[]).append({"time":now(),"message":f"{cfg['label']} pipeline started (PID {proc.pid}) using {pipeline_python()}."})
                # Resuming after a completed shot list must reopen visual review
                # before any image generation is allowed to proceed.
                resume_states=w.get("task_states") or {}
                review_status=(w.get("review_gate") or {}).get("status")
                if resume_states.get("shot-list",{}).get("status")=="done" and review_status not in ("approved","continued","skipped") and pipe in ("split-node","crayon-lore"):
                    w["stage"]="waiting"; w["review_gate"]=_new_review_gate(); w["current_task"]="image-refs"; w.setdefault("logs",[]).append({"time":now(),"message":f"Resume checkpoint: shot list already complete. Image-reference review required for {int(REVIEW_TIMEOUT_SECONDS)} seconds."}); suspend_process(proc.pid); _arm_review_timeout(wid, proc.pid)
                save_workflows()
                def _watch_render_output():
                    while proc.poll() is None:
                        try:
                            with LOCK:
                                cur=workflow_state(wid)
                                if cur:
                                    candidates=[cur.get("artifact_path"),cur.get("output_path")]
                                    candidates += [str(x) for x in (cur.get("output_candidates") or [])]
                                    ep=str((cur.get("values") or {}).get("episode_num") or (cur.get("values") or {}).get("episode") or "1").zfill(3)
                                    base=ROOT / ("Consciousness Protocol" if pipe=="consciousness-protocol" else ("Crayon Lore" if pipe=="crayon-lore" else ("Crayon Diet" if pipe=="crayon-diet" else ("Shorts" if pipe=="split-node-shorts" else "episodes"))))
                                    candidates += [str(x) for x in (base/"episodes"/f"ep{ep}"/"video").glob("*.mp4")] if (base/"episodes"/f"ep{ep}"/"video").is_dir() else []
                                    for q in candidates:
                                        if q and os.path.isfile(q):
                                            cur["output_path"]=q; cur["output_bytes"]=os.path.getsize(q); break
                                    save_workflows()
                        except Exception: pass
                        time.sleep(1)
                threading.Thread(target=_watch_render_output,daemon=True).start()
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
                                    # Normalize worker progress into a stable per-task contract.
                                    # Pipelines may emit 3/20 TTS, [TTS] 3/20, or 3 of 20.
                                    pm=re.search(r"(?:^|[\s\[])(\d+)\s*(?:/|of)\s*(\d+)(?:[^\d]|$)",msg,re.I)
                                    task_hint="aria-generation" if ww.get("pipeline")=="deep-space-social-club" and "aria" in low and "track" in low else None
                                    if not pm and task_hint:
                                        pm=re.search(r"(\d+)\s*(?:/|of)\s*(\d+)",msg,re.I)
                                    if not pm:
                                        pct=re.search(r"(?:\[([^\]]+)\]|^|\s)(\d{1,3})%",msg)
                                        if pct:
                                            task_hint=ww.get("current_task"); n=int(pct.group(2)); total=100; pm=(n,total,task_hint)
                                    if pm:
                                        if isinstance(pm,tuple): n,total,task_hint=pm
                                        else: n,total=int(pm.group(1)),max(1,int(pm.group(2)))
                                        task_hint=task_hint or None
                                        if task_hint is None:
                                            for token,keyname in (("tts","tts"),("voice","tts"),("parallax","parallax"),("video","render"),("shot","images"),("image","images"),("chapter","images"),("music","music"),("sentence","sentences"),("paragraph","paragraphs"),("upload","upload")):
                                                if token in low: task_hint=keyname; break
                                        task_hint=task_hint or ww.get("current_task")
                                        if task_hint:
                                            ww.setdefault("task_progress",{})[task_hint]={"done":n,"total":total,"count":f"{n}/{total}","percent":round(min(100,n*100/total),1),"updated_at":now()}
                                            ww["current_task_progress"]=round(min(100,n*100/total),1)
                                            ww.setdefault("task_outputs",{}).setdefault(task_hint,[]).append(msg)
                                    marker=re.match(r"\[TASK (START|DONE)\]\s+([a-z0-9-]+)", msg, re.I)
                                    if marker:
                                        action,key=marker.group(1).lower(),marker.group(2).lower()
                                        ww.setdefault("task_states",{})[key]={"status":"running" if action=="start" else "done","updated_at":now()}
                                        if action=="start":
                                            ww["current_task"]=key
                                            ww.setdefault("task_progress",{})[key]={"done":0,"total":0,"count":"0/0","percent":0,"updated_at":now()}
                                            if key == "upload" and ww.get("stage")=="running":
                                                ww["stage"]="uploading"
                                                workflow_event(ww,"render_complete_upload_started")
                                            ranges=DSS_TASK_RANGES if ww.get("pipeline")=="deep-space-social-club" else (CP_TASK_RANGES if ww.get("pipeline")=="consciousness-protocol" else (SPLIT_TASK_RANGES if ww.get("pipeline")=="split-node" else (SHORTS_TASK_RANGES if ww.get("pipeline")=="split-node-shorts" else (CRAYON_TASK_RANGES if ww.get("pipeline")=="crayon-diet" else LORE_TASK_RANGES))))
                                            if key.startswith("round-"):
                                                try:
                                                    n=int(key.split("-",1)[1]); total=max(1,int((ww.get("values") or {}).get("rounds",1))); lo=round((n-1)/total*45)
                                                except Exception: lo=1
                                                ww["progress"]=max(1,min(99,lo))
                                            else:
                                                ww["progress"]=max(1,min(99,ranges.get(key,(1,99))[0]))
                                        else:
                                            ww.setdefault("task_progress",{}).setdefault(key,{}) .update({"percent":100,"done":ww.get("task_progress",{}).get(key,{}).get("total",0),"updated_at":now()})
                                            if key == "shot-list" and ww.get("stage")=="running" and ww.get("pipeline") in ("split-node","crayon-lore") and (ww.get("review_gate") or {}).get("status") not in ("waiting","editing","approved","continued","skipped","auto-continued"):
                                                ww["stage"]="waiting"; ww["review_gate"]=_new_review_gate(); notification_log("image_ref_review_required",workflow_id=wid,pipeline=ww.get("pipeline")); ww.setdefault("logs",[]).append({"time":now(),"message":f"Image-reference review required. Pipeline paused for {int(REVIEW_TIMEOUT_SECONDS)} seconds."}); suspend_process(proc.pid); _arm_review_timeout(wid, proc.pid)
                                            ranges=DSS_TASK_RANGES if ww.get("pipeline")=="deep-space-social-club" else (CP_TASK_RANGES if ww.get("pipeline")=="consciousness-protocol" else (SPLIT_TASK_RANGES if ww.get("pipeline")=="split-node" else (SHORTS_TASK_RANGES if ww.get("pipeline")=="split-node-shorts" else (CRAYON_TASK_RANGES if ww.get("pipeline")=="crayon-diet" else LORE_TASK_RANGES))))
                                            if key.startswith("round-"):
                                                try:
                                                    n=int(key.split("-",1)[1]); total=max(1,int((ww.get("values") or {}).get("rounds",1))); hi=round(n/total*45)
                                                except Exception: hi=45
                                            else: hi=ranges.get(key,(1,99))[1]
                                            ww["progress"]=max(1,min(99,hi))
                                    elif ww.get("current_task"):
                                        ranges=DSS_TASK_RANGES if ww.get("pipeline")=="deep-space-social-club" else (CP_TASK_RANGES if ww.get("pipeline")=="consciousness-protocol" else (SPLIT_TASK_RANGES if ww.get("pipeline")=="split-node" else (SHORTS_TASK_RANGES if ww.get("pipeline")=="split-node-shorts" else (CRAYON_TASK_RANGES if ww.get("pipeline")=="crayon-diet" else LORE_TASK_RANGES))))
                                        lo,hi=ranges.get(ww["current_task"],(1,99)); ww["progress"]=min(hi,round(float(ww.get("progress",lo))+0.1,1))
                                    if low.startswith("[remotion audio]"):
                                        md=re.search(r"duration=([0-9.]+)s.*fps=([0-9.]+)",msg,re.I)
                                        if md:
                                            ww["audio_duration_seconds"]=float(md.group(1)); ww["video_duration"]=float(md.group(1)); ww["render_fps"]=float(md.group(2))
                                    fm=re.search(r"\[remotion frames\]\s+total=(\d+)\s+rendered=(\d+)",msg,re.I)
                                    if fm:
                                        ww["render_total_frames"]=int(fm.group(1)); ww["rendered_frames"]=int(fm.group(2))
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
                                    elif ww.get("pipeline")=="split-node":
                                        # Split Node emits explicit markers; never infer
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
                                    ww["progress"]=94 if pipe in ("split-node","split-node-shorts") else 98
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
                            if verified and pipe=="split-node" and ww.get("parent_video_url"):
                                _launch_linked_shorts(wid,ww)
                            save_workflows()
                threading.Thread(target=_capture_pipeline_output,daemon=True).start()
            return json_response(self,202,{"ok":True,"pipeline":pipe,"pid":proc.pid,"status":"started","workflow_id":wid,"resume_contract":"manifest-reconcile","youtube_auth_failed":auth_failed,"youtube_channel":cfg["channel"]})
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
    cfg=PIPELINES.get("split-node-shorts")
    if not cfg or not cfg["script"].exists():
        parent.setdefault("logs",[]).append({"time":now(),"message":"Shorts child launch failed: real Shorts pipeline is unavailable."})
        return
    env=os.environ.copy()
    env.update({"WEB_RUN":"1","MUSIC_BACKEND":"pixabay","PIXABAY_MUSIC_CACHE":str(ROOT/"pixabay music"),"WEB_PARENT_WORKFLOW_ID":str(parent_wid),"WEB_PARENT_VIDEO_URL":url,"WEB_PARENT_VIDEO_ID":str(parent.get("parent_video_id", "")),"WEB_RELATED_VIDEO_URL":url,"WEB_SHORT_COUNT":str(max(0,int(vals.get("short_count",3) or 3))),"WEB_EPISODE":str(vals.get("episode_num", "")),"WEB_TOPIC":str(vals.get("topic", "")),"WEB_RSS_FEEDS":json.dumps(vals.get("rss_feeds",[])),"WEB_UPLOAD_TO_YOUTUBE":"1","YOUTUBE_UPLOAD_ENABLED":"1","SHORTS_FROM_EPISODE":"1","SHORTS_RELATED_VIDEO_URL":url})
    try:
        child_id=uuid.uuid4().hex
        child={"id":child_id,"pipeline":"split-node-shorts","parent_workflow_id":parent_wid,"parent_video_url":url,"parent_video_id":parent.get("parent_video_id",""),"values":{**vals,"parent_video_url":url,"upload_to_youtube":"yes"},"stage":"starting","progress":0,"logs":[{"time":now(),"message":"Linked Shorts child started after parent upload."}],"created_at":now()}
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
    env=os.environ.copy(); env.update({"WEB_RUN":"1","MUSIC_BACKEND":"pixabay","PIXABAY_MUSIC_CACHE":str(ROOT/"pixabay music"),"SKIP_RESUME_MENU":"1","SCHEDULED_UPLOAD":"1","SCHEDULE_ID":str(job.get("id","")),"LLM_PROVIDER":os.environ.get("SYSTEM_BREAKERS_LLM_PROVIDER","bonsai"),"LLM_MODEL":os.environ.get("SYSTEM_BREAKERS_LLM_MODEL","bonsai-27b-q1_0")})
    vals=job.get("values") or {}
    for k,v in vals.items(): env["WEB_"+str(k).upper()]=str(v)
    cmd=[pipeline_python(),str(cfg["script"])]
    if pipe=="consciousness-protocol": cmd += ["all","--episode",str(vals.get("episode","1"))]
    proc=subprocess.Popen(cmd,cwd=str(cfg["script"].parent),env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0))
    PROCS[pipe]=proc.pid
    job["workflow_id"] = job.get("workflow_id") or uuid.uuid4().hex
    task_ranges = CP_TASK_RANGES if pipe=="consciousness-protocol" else (SPLIT_TASK_RANGES if pipe=="split-node" else (SHORTS_TASK_RANGES if pipe=="split-node-shorts" else (CRAYON_TASK_RANGES if pipe=="crayon-diet" else LORE_TASK_RANGES)))
    wf={"id":job["workflow_id"],"pipeline":pipe,"values":vals,"stage":"running","progress":1,"logs":[],"task_states":{k:{"status":"pending"} for k in task_ranges},"task_outputs":{},"schedule_id":job.get("id"),"created_at":now(),"pid":proc.pid}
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

_SERVER_LOCK_HANDLE=None
def acquire_control_server_lock():
    global _SERVER_LOCK_HANDLE
    lock_path=ROOT/".system_breakers_control.lock"
    handle=open(lock_path,"a+b")
    try:
        handle.seek(0)
        if os.name=="nt":
            import msvcrt; msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl; fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except (OSError,IOError):
        handle.close();print("System Breakers control server already running; exiting duplicate.",flush=True);return False
    handle.seek(0,2)
    if handle.tell()==0:
        handle.write(b"1");handle.flush()
    _SERVER_LOCK_HANDLE=handle
    return True

def _tts_engine():
    """Return the engine name reported on :8769, or None if nothing answers."""
    try:
        raw=urllib.request.urlopen(f'http://127.0.0.1:{int(os.getenv("POCKETTTS_PORT","8769"))}/health',timeout=2).read(400)
        try: return json.loads(raw.decode('utf-8','replace')).get('engine')
        except Exception: return 'unknown'
    except Exception:
        return None

def start_tts_server():
    """Ensure the Breeze TTS stack owns :8769.

    Breeze replaced PocketTTS. This must never fall back to spawning PocketTTS:
    the Breeze shim is fed inline emotion tags, and PocketTTS would read those
    tags aloud as words.
    """
    port=int(os.getenv('POCKETTTS_PORT','8769'))
    engine=_tts_engine()
    if engine:
        if engine=='breeze-tts-2-q8_0':
            print(f'Breeze TTS already running on :{port}',flush=True)
        else:
            print(f'[WARN] :{port} is serving "{engine}", not the Breeze shim. '
                  f'Stop it before generating or emotion tags will be spoken.',flush=True)
        return None
    bat=Path(os.getenv('BREEZE_TTS_LAUNCHER',str(ROOT/'BreezeTTS-Server.bat')))
    if not bat.is_file():
        print(f'[WARN] Breeze TTS launcher missing: {bat}',flush=True); return None
    print('Starting Breeze TTS stack...',flush=True)
    # Launch .bat via PowerShell's Start-Process so cmd.exe does not reinterpret
    # the quoted Start Menu path as a literal command token.
    escaped_bat = str(bat).replace("'", "''")
    escaped_cwd = str(bat.parent).replace("'", "''")
    launch = (f"Start-Process -FilePath '{escaped_bat}' "
              f"-WorkingDirectory '{escaped_cwd}' -WindowStyle Minimized")
    proc=subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", launch],
                          cwd=str(bat.parent), stdout=subprocess.DEVNULL,
                          stderr=subprocess.STDOUT,
                          creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0))
    # The backend has to load a 3.5 GB model and CUDA context before the shim
    # answers, so allow a generous window.
    for _ in range(150):
        time.sleep(1)
        if _tts_engine()=='breeze-tts-2-q8_0':
            print(f'Breeze TTS ready on :{port} (launcher pid={proc.pid})',flush=True); return proc
    print('[WARN] Breeze TTS did not become ready in time',flush=True); return proc

# Retained for callers that still use the old name.
start_pockettts_server = start_tts_server

def start_rack4master_server():
    root=Path(os.getenv('RACK4MASTER_ROOT',ROOT/'Deep Space Social Club'/'rack4master-reference')); port=int(os.getenv('RACK4MASTER_PORT','8788'))
    try: urllib.request.urlopen(f'http://127.0.0.1:{port}/',timeout=1).read(32); print(f'Rack4master already running on :{port}',flush=True); return None
    except Exception: pass
    if not (root/'index.html').is_file(): print(f'Rack4master unavailable: {root}',flush=True); return None
    proc=subprocess.Popen([sys.executable,'-m','http.server',str(port),'--bind','127.0.0.1','--directory',str(root)],stdout=subprocess.DEVNULL,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NEW_PROCESS_GROUP',0))
    for _ in range(20):
        time.sleep(.25)
        try:
            if urllib.request.urlopen(f'http://127.0.0.1:{port}/',timeout=1).status==200: print(f'Rack4master ready on :{port} pid={proc.pid}',flush=True); return proc
        except Exception: pass
    proc.terminate(); print('Rack4master failed health check',flush=True); return None

def start_aria_server():
    configured=os.getenv("ARIA_SERVER_EXE")
    exe=Path(configured) if configured else Path(r"F:/aaaaaVIBECODING/aria/aria-server-q8.exe")
    if not exe.is_file() and not configured: exe=Path(r"F:/aaaaaVIBECODING/aria/aria-server.exe")
    model=Path(os.getenv("ARIA_MODEL",r"F:/aaaaaVIBECODING/aria/models/medium"))
    port=int(os.getenv("ARIA_SERVER_PORT","8321"))
    if not exe.is_file() or not model.is_dir():
        print(f"Aria server unavailable: exe={exe} model={model}",flush=True); return None
    try:
        req=urllib.request.urlopen(f"http://127.0.0.1:{port}/health",timeout=1); req.read(); print(f"Aria server already running on :{port}",flush=True); return None
    except Exception: pass
    env=os.environ.copy(); env.setdefault('ARIA_W8A8','1')
    flags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0) | getattr(subprocess,"CREATE_NO_WINDOW",0)
    proc=subprocess.Popen([str(exe),"-m",str(model),"--port",str(port),"--device",os.getenv("ARIA_DEVICE","cuda")],cwd=str(exe.parent),env=env,stdout=subprocess.DEVNULL,stderr=subprocess.STDOUT,creationflags=flags)
    for _ in range(60):
        time.sleep(1)
        try:
            r=urllib.request.urlopen(f"http://127.0.0.1:{port}/health",timeout=2)
            if r.status==200: print(f"Aria server ready on :{port} pid={proc.pid}",flush=True); return proc
        except Exception: pass
    proc.terminate(); print("Aria server failed health check",flush=True); return None

def main():
    aria_proc=None; rack_proc=None; tts_proc=None
    os.chdir(ROOT)
    if not acquire_control_server_lock(): return
    if os.getenv("SYSTEM_BREAKERS_SKIP_LOCAL_SERVICES") == "1":
        print("Aria/PocketTTS startup skipped by SYSTEM_BREAKERS_SKIP_LOCAL_SERVICES=1", flush=True)
        rack_proc=start_rack4master_server()
    else:
        aria_proc=start_aria_server(); rack_proc=start_rack4master_server(); tts_proc=start_pockettts_server()
    os.environ["ARIA_SERVER_URL"]=f"http://127.0.0.1:{os.getenv('ARIA_SERVER_PORT','8321')}"
    reconcile_workflows()
    print(f"YouTube auth cache loaded for {len(auth_states())} channels; explicit verify remains available",flush=True)
    threading.Thread(target=scheduler_loop,daemon=True).start()
    threading.Thread(target=generation_queue_loop,daemon=True).start()
    print(f"System Breakers control app: http://{HOST}:{PORT}/system_breakers.html",flush=True)
    try:
        ThreadingHTTPServer((HOST,PORT),Handler).serve_forever()
    finally:
        _kill_aria_executable()
        for child_name, child in (("Aria", aria_proc), ("Rack4master", rack_proc), ("BreezeTTS", tts_proc)):
            if child is not None and child.poll() is None:
                print(f"Stopping owned {child_name} service pid={child.pid}",flush=True)
                try:
                    subprocess.run(["taskkill","/PID",str(child.pid),"/T","/F"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
                except Exception:
                    try: child.terminate()
                    except Exception: pass
if __name__=="__main__":
    try: main()
    except KeyboardInterrupt:
        print("System Breakers control server stopped.",flush=True)

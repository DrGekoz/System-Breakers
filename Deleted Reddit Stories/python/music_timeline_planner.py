"""Deterministic context-aware DRS music planner and timeline renderer.

Consumes the offline AudioMuse CLAP/MusicNN analysis produced by
analyze_real_music.py, preserves source creation order/pairs, maps each episode
segment to a compatible source region, and renders an exact-duration music bed
with 5-second crossfades. Does not start an LLM, TTS engine, AudioMuse server,
or GPU model.
"""
from __future__ import annotations
import argparse
import copy
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
MUSIC_ROOT=ROOT/"cache"/"music"
REAL_MUSIC=MUSIC_ROOT/"REAL music"
ANALYSIS_PATH=MUSIC_ROOT/"real_music_analysis.json"
CROSSFADE=5.0
MIN_CUE_SECONDS=10.0

sys.path.insert(0,str(HERE))
from ffmpeg_tools import FFMPEG,FFPROBE

PROMPT_IDS={"ominous","rising_suspense","sub_bass_drop","urgent_pulse","sad_reflective","compassionate","anger_confrontation","mystery","relief_survival","title_sting","commentary","transition","outro","prepared_piano","sub_drone","industrial","cosmic","folk_horror","gothic","analog_horror","subaquatic","clinical_horror","liminal","eerie_synthwave"}
CATEGORY_TARGETS={
 "intro":["rising_suspense","ominous","sub_bass_drop","eerie_synthwave","intro"],
 "story_title":["title_sting","sub_bass_drop","ominous","transition"],
 "master_title":["title_sting","ominous","rising_suspense"],
 "story_body":["ominous","mystery","rising_suspense"],
 "comments":["commentary","compassionate","sad_reflective","mystery"],
 "comments_plus_transition":["commentary","transition","ominous","mystery"],
 "transition":["transition","rising_suspense","ominous","mystery"],
 "outro":["outro","relief_survival","compassionate","sad_reflective"],
 "story_body":["story_body","dark_ambient","suspenseful"]
}
EMOTION_TARGETS={
 "fear":["ominous","rising_suspense","mystery"],
 "panic":["urgent_pulse","sub_bass_drop","rising_suspense"],
 "grief":["sad_reflective","compassionate","prepared_piano","outro"],
 "anger":["anger_confrontation","urgent_pulse","industrial"],
 "empathy":["compassionate","commentary","sad_reflective","prepared_piano"],
 "relief":["relief_survival","outro","compassionate"],
 "mystery":["mystery","ominous","cosmic","liminal"],
 "disgust":["ominous","clinical_horror","industrial"],
 "neutral":["mystery","ominous","commentary"],
}
# File-name/prompt wording is an explicit semantic signal; specialized tags are
# deliberately more reliable than broad AudioMuse cosine scores.
FILE_TAG_RULES={
 "intro": ["real intro"],
 "eerie_synthwave": ["synthwave","synth","electronic","synths"],
 "urgent_pulse": ["pulse","pulsing","kicks","driving pace","medium intensity","creeping bass","slightly more"],
 "sub_bass_drop": ["drop","sub-bass kicks","sub bass kicks"],
 "sub_drone": ["sub bass","sub-bass","subwoofer","low drone","deep sub"],
 "prepared_piano": ["piano","upright piano"],
 "sad_reflective": ["sad","grief","piano","slow guitar","reflective"],
 "compassionate": ["sad","piano","guitar harmonics","reflective","very stripped back"],
 "commentary": ["leave space for dialogue","stripped back","minimalist","spacious","piano","guitar harmonics"],
 "industrial": ["industrial","sci-fi","science fiction","airlock","circuit","cold storage","pressure hull"],
 "cosmic": ["cosmic","surreal","reality-bending","gravemouth","sine eater"],
 "folk_horror": ["folk horror","pagan","bristlewood","hollow cask","organic dread"],
 "gothic": ["gothic","religious","vespers","votive","sacred","church"],
 "analog_horror": ["analog","tape rot","tracking error","slasher","lo-fi","lofi"],
 "subaquatic": ["subaquatic","underwater","drowning","crush depth","pressure bloom","pressure"],
 "clinical_horror": ["clinical","body-horror","body horror","negative pressure","blue code","psychiatric"],
 "liminal": ["liminal","corridor","unoccupied floor","empty stairwell","service corridor","closed circuit","false room","sublevel"],
 "mystery": ["weird","strange","uncanny","mystery","unknown","false room","buried key","empty stairwell"],
 "ominous": ["horror","eerie","creepy","dread","dark","pressure","cold","buried","dead airlock"],
 "rising_suspense": ["suspense","rise","swells","swelling","tension","creeping","slow atmospheric"],
 "relief_survival": ["survival","resolution","reflective","piano","guitar harmonics"],
 "outro": ["piano","slow guitar","reflective","sparse","ambient"],
 "title_sting": ["drop","sub-bass kicks","impact","kicks","suspense dropping"],
 "transition": ["pulse","suspense","creeping","sub bass","sub-bass","cinematic"],
}
EMOTION_WORDS={
 "fear": ["afraid","fear","frightened","terrified","scared","panic","horror","dread","threat","danger","trapped","stalked","scream","nightmare","haunted"],
 "panic": ["panic","running","chase","chased","escape","flee","pursuit","sprinting","urgent","breathless","cornered"],
 "grief": ["grief","grieving","sad","sadness","mourn","mourning","died","death","dead","lost","loss","lonely","crying","tears","missed"],
 "anger": ["angry","anger","rage","furious","revenge","fight","attacked","attack","violent","violence","blood","hate","abuse","abusive"],
 "empathy": ["victim","survivor","survived","vulnerable","helped","comforted","comfort","supported","compassion","care","kindness","helpless","traumatized"],
 "relief": ["safe","escaped","survived","saved","relieved","relief","finally","recovered","healed","hopeful","hope","rescued"],
 "disgust": ["disgusting","repulsive","sickening","horrific","cruel","predator","molested","molestation","rape","raped","rapist","incest","tortured"],
 "mystery": ["strange","weird","mystery","unknown","secret","unexplained","unusual","uncanny","mysterious","discovered","discovery","hidden","shadow"],
}


def _sha(text:str)->str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def _atomic_json(path:Path,data:dict)->None:
    tmp=path.with_suffix(path.suffix+".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(path)

def _norm_path(value)->str:
    if not value:return ""
    return str(value).replace("/","\\").casefold()

def _duration(path:Path)->float:
    p=subprocess.run([FFPROBE,"-v","error","-show_entries","format=duration","-of","csv=p=0",str(path)],capture_output=True,text=True)
    if p.returncode: raise RuntimeError(f"ffprobe failed for {path}: {p.stderr[-400:]}")
    return float(p.stdout.strip())

def _timeline_hash(manifest:dict,textmap:dict)->str:
    items=[]
    for i,x in enumerate(manifest.get("timeline") or []):
        audio=_norm_path(x.get("audio"))
        txt=textmap.get(audio,"")
        items.append({"i":i,"kind":x.get("kind"),"story":x.get("story"),"duration":float(x.get("duration") or 0),
                      "audio":x.get("audio"),"video":x.get("video"),"text_sha256":_sha(txt)})
    return _sha(json.dumps({"episode":manifest.get("episode"),"timeline":items},sort_keys=True,ensure_ascii=False,separators=(",",":")))

def _manifest_text(ep:Path)->dict:
    result={}
    tts=ep/"tts_manifest.json"
    if tts.exists():
        try:
            data=json.loads(tts.read_text(encoding="utf-8"))
            for p in data.get("parts",[]):
                ap=p.get("tts_path") or p.get("audio")
                if ap:result[_norm_path(ap)]=str(p.get("tts_text") or p.get("text") or p.get("transcript_text") or "")
            for c in data.get("comments",[]):
                ap=c.get("tts_path") or c.get("audio")
                if ap:result[_norm_path(ap)]=str(c.get("tts_text") or c.get("text") or "")
        except Exception as exc:
            raise RuntimeError(f"invalid tts_manifest.json: {exc}") from exc
    for p in ep.glob("story_*_comments_transcript.txt"):
        m=re.match(r"story_(\d+)_comments_transcript",p.stem)
        if m:result[f"comments:{int(m.group(1))}"]=p.read_text(encoding="utf-8",errors="replace")
    for p in ep.glob("transition_*_transcript.txt"):
        result[p.stem.casefold()]=p.read_text(encoding="utf-8",errors="replace")
    for name in ("intro_transcript.txt","intro.txt","outro_transcript.txt","outro.txt"):
        p=ep/name
        if p.exists():result[name.casefold()]=p.read_text(encoding="utf-8",errors="replace")
    return result

def _story_title(ep:Path,n:int)->str:
    p=ep/f"story_{n:02d}.json"
    if p.exists():
        try:
            data=json.loads(p.read_text(encoding="utf-8"))
            return str(data.get("title") or data.get("story_title") or "")
        except Exception:pass
    return ""

def _item_text(ep:Path,item:dict,textmap:dict,transition_no:int)->str:
    kind=str(item.get("kind") or "")
    story=int(item.get("story") or 0)
    audio=_norm_path(item.get("audio"))
    if audio and textmap.get(audio):return textmap[audio]
    if kind=="story_card":return ""
    if kind=="story_title":return _story_title(ep,story)
    if kind=="comments":
        return textmap.get(f"comments:{story}",_story_title(ep,story))
    if kind=="transition":
        k=f"transition_{transition_no:02d}_transcript"
        return textmap.get(k,"transition into the next story")
    if kind=="synctoon_intro":return textmap.get("intro_transcript.txt",textmap.get("intro.txt","opening narration"))
    if kind=="synctoon_outro":return textmap.get("outro_transcript.txt",textmap.get("outro.txt","closing narration"))
    if kind=="warning":raise RuntimeError("music planner received a retired standalone warning timeline cue")
    return str(item.get("title") or kind)

def _emotion(text:str)->tuple[str,dict]:
    words=re.findall(r"[a-z][a-z'-]+",(text or "").casefold())
    joined=" ".join(words)
    scores={k:0 for k in EMOTION_WORDS}
    for label,lex in EMOTION_WORDS.items():
        for term in lex:
            if " " in term:
                scores[label]+=joined.count(term)*2
            else:
                scores[label]+=sum(1 for w in words if w==term)
    ranked=sorted(scores.items(),key=lambda kv:(-kv[1],kv[0]))
    selected=ranked[0][0] if ranked and ranked[0][1]>0 else "mystery"
    if selected=="fear" and scores.get("panic",0)>=scores["fear"]:selected="panic"
    return selected,{k:v for k,v in ranked if v>0}

def _file_tags(track:dict)->set[str]:
    text=str(track.get("filename","")).casefold()
    tags=set()
    for tag,needles in FILE_TAG_RULES.items():
        if any(term in text for term in needles):tags.add(tag)
    return tags

def _category(item:dict)->str:
    k=str(item.get("kind") or "")
    return {"synctoon_intro":"intro","synctoon_outro":"outro","story_title":"story_title",
            "master_title":"master_title","comments":"comments","transition":"transition",
            "story_card":"story_body"}.get(k,"transition")

def _is_synctoon(item:dict)->bool:
    k=str(item.get("kind") or "")
    return k in {"synctoon_intro","synctoon_outro","comments","transition"} or "synctoon" in str(item.get("video") or "").casefold()

def _prepare_items(ep:Path,manifest:dict,textmap:dict)->list[dict]:
    out=[];cursor=0.0;transition_no=0
    for idx,item in enumerate(manifest.get("timeline") or []):
        dur=float(item.get("duration") or 0)
        if dur<=0:raise RuntimeError(f"timeline item {idx} has invalid duration {dur}")
        if item.get("kind")=="transition":transition_no+=1
        text=_item_text(ep,item,textmap,transition_no)
        emotion,emotion_counts=_emotion(text)
        out.append({"timeline_index":idx,"kind":item.get("kind"),"story":int(item.get("story") or 0) or None,
                    "duration":dur,"start_seconds":cursor,"end_seconds":cursor+dur,
                    "audio":item.get("audio"),"video":item.get("video"),"text":text,
                    "emotion":emotion,"emotion_counts":emotion_counts,"synctoon":_is_synctoon(item)})
        cursor+=dur
    if not out:raise RuntimeError("render_manifest has no timeline entries")
    return out

def _group_music_blocks(items:list[dict],min_track_seconds:float)->list[dict]:
    max_hold=min(85.0,max(10.0,min_track_seconds-CROSSFADE))
    blocks=[];i=0
    while i<len(items):
        item=items[i];kind=item["kind"]
        if kind=="story_card":
            group=[item];total=item["duration"];emotion=item["emotion"];story=item["story"];j=i+1
            while j<len(items):
                nxt=items[j]
                if nxt["kind"]!="story_card" or nxt["story"]!=story or total+nxt["duration"]>max_hold:break
                if nxt["emotion"]!=emotion and nxt["emotion"]!="mystery" and emotion!="mystery":break
                group.append(nxt);total+=nxt["duration"]
                if emotion=="mystery" and nxt["emotion"]!="mystery":emotion=nxt["emotion"]
                j+=1
            blocks.append(_make_block(group,"story_body",emotion,story,"story narration"))
            i+=len(group);continue
        # Consecutive comment/personal-thought and Synctoon transition segments
        # form one music span. The renderer currently emits thoughts inside the
        # comment transcript; this also handles future split comment entries.
        if kind in {"comments","transition"} and item["synctoon"]:
            group=[item];j=i+1
            while j<len(items) and items[j]["kind"] in {"comments","transition"} and items[j]["synctoon"]:
                group.append(items[j]);j+=1
            if len(group)>1:
                roles={x["kind"] for x in group}
                category="comments_plus_transition" if roles=={"comments","transition"} else _category(item)
                emotion=next((x["emotion"] for x in group if x["kind"]=="comments"),item["emotion"])
                blocks.append(_make_block(group,category,emotion,item["story"],"comments + transition carryover" if category=="comments_plus_transition" else "adjacent Synctoon carryover"))
                i+=len(group);continue
        cat=_category(item)
        blocks.append(_make_block([item],cat,item["emotion"],item["story"],f"dedicated {cat} cue"))
        i+=1
    # Any unusually long block is divided without changing the underlying timeline.
    split=[]
    for block in blocks:
        if block["duration"]<=max_hold+0.001:
            split.append(block);continue
        remaining=block["duration"];cursor=block["start_seconds"];part=1
        while remaining>0.001:
            d=min(max_hold,remaining)
            sub=copy.deepcopy(block);sub["duration"]=d;sub["start_seconds"]=cursor;sub["end_seconds"]=cursor+d
            sub["label"]+=f" (part {part})";sub["part"]=part
            split.append(sub);remaining-=d;cursor+=d;part+=1
    return split

def _make_block(rows:list[dict],category:str,emotion:str,story,reason:str)->dict:
    text="\n".join(x.get("text","") for x in rows if x.get("text"))
    return {"timeline_indices":[x["timeline_index"] for x in rows],"categories":list(dict.fromkeys(x["kind"] for x in rows)),
            "category":category,"story":story,"emotion":emotion,"text":text,
            "start_seconds":rows[0]["start_seconds"],"end_seconds":rows[-1]["end_seconds"],
            "duration":sum(x["duration"] for x in rows),"label":reason,
            "synctoon_carryover":len(rows)>1 and all(x["synctoon"] for x in rows)}

def _target_ids(block:dict)->list[str]:
    base=CATEGORY_TARGETS.get(block["category"],CATEGORY_TARGETS["story_body"])
    emo=EMOTION_TARGETS.get(block.get("emotion"),EMOTION_TARGETS["mystery"])
    out=[]
    for x in base+emo:
        if x in PROMPT_IDS and x not in out:out.append(x)
    return out

def _score_stats(analysis:dict)->dict:
    vals=defaultdict(list)
    for track in analysis["tracks"]:
        for win in track["audiomuse"]["windows"]:
            for k,v in win["clap_scores"].items():vals[k].append(float(v))
    result={}
    for k,arr in vals.items():
        mean=sum(arr)/len(arr);var=sum((x-mean)**2 for x in arr)/max(1,len(arr)-1)
        result[k]=(mean,max(math.sqrt(var),0.01))
    return result

def _window_for(track:dict,start:float)->dict:
    wins=track["audiomuse"]["windows"]
    return min(wins,key=lambda w:abs(float(w["start_seconds"])-start))

def _source_candidates(track:dict,needed:float,block:dict,used_offsets:list[float],stats:dict)->list[dict]:
    total=float(track["duration_seconds"]);st=track["audiomuse"]["structure"]
    positions={0.0}
    for w in track["audiomuse"]["windows"]:positions.add(round(float(w["start_seconds"]),3))
    marker_by_pos=[]
    for kind,key in (("rise","rise_candidates"),("drop","drop_candidates"),("peak","energy_peak_candidates")):
        for m in st.get(key,[]):
            pos=max(0.0,float(m["time_seconds"]))
            if pos+needed<=total+0.05:
                positions.add(round(pos,3));marker_by_pos.append((pos,kind,m))
    targets=_target_ids(block)
    chosen=[]
    for pos in sorted(positions):
        if pos+needed>total+0.05:continue
        w=_window_for(track,pos)
        # CLAP rankings are normalized against this whole library, not called
        # probabilities; this prevents one generic text prompt dominating.
        z=[]
        for tag in targets:
            if tag not in stats or tag not in w["clap_scores"]:continue
            mean,sd=stats[tag]
            z.append(max(-2.5,min(2.5,(float(w["clap_scores"][tag])-mean)/sd)))
        clap_score=(sum(z)/len(z)+2.5)/5.0 if z else 0.5
        ftag=_file_tags(track)
        lexical=len(set(targets)&ftag)/max(1,len(set(targets)))
        # Reward directly named content tags even if they are not all in the
        # target list (e.g. a cosmic horror story and a Cosmic track).
        if block.get("emotion")=="mystery" and "cosmic" in ftag:lexical+=0.22
        if block.get("emotion")=="grief" and "prepared_piano" in ftag:lexical+=0.22
        if block.get("emotion")=="panic" and ("sub_bass_drop" in ftag or "urgent_pulse" in ftag):lexical+=0.18
        lexical=min(1.0,lexical)
        rel=float(w["rms_dbfs"])-float(st.get("median_window_dbfs") or w["rms_dbfs"])
        emo=block.get("emotion")
        if emo in {"grief","empathy","relief"} or block["category"] in {"comments","outro"}:
            energy=max(0.0,min(1.0,0.65-rel/20.0))
        elif emo in {"panic","anger","disgust"} or block["category"] in {"intro","story_title","transition","master_title"}:
            energy=max(0.0,min(1.0,0.45+rel/18.0))
        else:
            energy=max(0.0,min(1.0,0.65-abs(rel)/25.0))
        struct=0.0;marker=None
        for mp,mkind,mrec in marker_by_pos:
            if abs(pos-mp)<=0.01:
                if mkind=="rise" and block["category"] in {"intro","story_title","master_title","transition"}:
                    struct=max(struct,0.22);marker={"kind":"rise","time_seconds":mp,"delta_db":mrec.get("rise_db")}
                elif mkind=="drop" and (block["category"] in {"story_title","master_title","transition"} or emo in {"panic","anger"}):
                    struct=max(struct,0.25);marker={"kind":"drop","time_seconds":mp,"delta_db":mrec.get("drop_db")}
                elif mkind=="peak" and block["category"] in {"story_title","master_title"}:
                    struct=max(struct,0.12);marker={"kind":"peak","time_seconds":mp,"level_dbfs":mrec.get("level_dbfs")}
        long_intro=bool(st.get("long_intro_likely"))
        if long_intro and pos<5:struct-=0.3
        for old in used_offsets:
            if abs(pos-old)<=10:struct-=0.35
            elif abs(pos-old)<=30:struct-=0.12
        # Text/file identity is the reliable cue; CLAP ranks measured audio.
        score=0.45*clap_score+0.38*lexical+0.10*energy+0.12*struct
        if long_intro and pos>=15:score+=0.04
        if block["category"]=="intro" and "intro" in ftag:score+=0.35
        chosen.append({"source_start_seconds":pos,"window_start_seconds":float(w["start_seconds"]),
                       "clap_score":round(clap_score,6),"filename_match_score":round(lexical,6),
                       "energy_match_score":round(energy,6),"structure_score":round(struct,6),
                       "score":round(score,6),"marker":marker,"long_intro_avoided":bool(long_intro and pos>=5),
                       "rms_dbfs":float(w["rms_dbfs"]),"clap_scores":w["clap_scores"]})
    return chosen

def _select_cue(block:dict,tracks:list[dict],stats:dict,uses:Counter,group_uses:Counter,offset_uses:dict,previous:dict|None,clip_length:float)->dict:
    candidates=[]
    targets=_target_ids(block)
    for track in tracks:
        positions=_source_candidates(track,clip_length,block,offset_uses.get(track["filename"],[]),stats)
        for pos in positions:
            score=pos["score"]
            recent=uses[track["filename"]]
            score-=min(0.22,recent*0.035)
            if previous and previous.get("filename")==track["filename"]:score-=0.45
            if previous and previous.get("pair_group")==track["pair_group"] and previous.get("filename")!=track["filename"]:
                score+=0.04
            score-=min(0.10,group_uses[track["pair_group"]]*0.012)
            if block["category"]=="intro" and "real intro" in track["filename"].casefold():score+=0.75
            candidates.append((score,track,pos))
    if not candidates:raise RuntimeError(f"no music source region can fit cue {block['label']} ({clip_length:.2f}s)")
    candidates.sort(key=lambda x:(-x[0],x[1]["creation_order"],x[2]["source_start_seconds"]))
    score,track,pos=candidates[0]
    return {"track":track,"candidate":pos,"score":round(score,6),"target_ids":targets}

def _episode_progress(out: Path, percent: float, detail: str) -> None:
    """Publish truthful live music-stage progress for the Start Menu dashboard.

    Progress is best-effort telemetry: a concurrent renderer or Windows file
    scanner must not fail an otherwise complete music/episode build.
    """
    import time
    import tempfile
    ep = Path(out).parent
    path = ep / "master_pipeline_progress.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception:
        state = {}
    state.update({"episode": str(ep.resolve()), "stage": "music", "status": "running",
                  "percent": round(max(0.0, min(100.0, float(percent))), 2),
                  "detail": str(detail), "updated": time.time()})
    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                         prefix=path.name + ".", suffix=".tmp",
                                         dir=str(path.parent), delete=False) as handle:
            tmp_name = handle.name
            json.dump(state, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(8):
            try:
                os.replace(tmp_name, path)
                tmp_name = None
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except OSError as exc:
        print(f"[PROGRESS] music progress file unavailable (continuing): {exc}", flush=True)
    finally:
        if tmp_name:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass
    print(f"[PROGRESS] {state['percent']:.2f}% music: {detail}", flush=True)


def _music_artifact_stamp(path: Path) -> dict:
    stat = path.stat()
    return {"path": str(path.resolve()), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _music_receipt_current(dest: Path, fingerprint: str, expected_duration: float) -> bool:
    receipt_path = dest.with_suffix(dest.suffix + ".receipt.json")
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        return (dest.is_file() and dest.stat().st_size > 1000
                and receipt.get("algorithm_version") == 2
                and receipt.get("fingerprint") == fingerprint
                and receipt.get("artifact") == _music_artifact_stamp(dest)
                and abs(_duration(dest) - expected_duration) <= 0.12)
    except Exception:
        return False


def _write_music_receipt(dest: Path, fingerprint: str, duration: float) -> None:
    receipt_path = dest.with_suffix(dest.suffix + ".receipt.json")
    tmp = receipt_path.with_suffix(receipt_path.suffix + ".tmp")
    tmp.write_text(json.dumps({"algorithm_version": 2, "fingerprint": fingerprint,
                               "duration_seconds": round(float(duration), 6),
                               "artifact": _music_artifact_stamp(dest)}, indent=2), encoding="utf-8")
    tmp.replace(receipt_path)


def _encode_music_bed(final_pcm: Path, out: Path, total: float) -> None:
    cmd=[FFMPEG,"-y","-v","error","-i",str(final_pcm),"-af",f"atrim=duration={total:.6f},asetpts=PTS-STARTPTS",
         "-c:a","aac","-b:a","320k","-ar","48000","-ac","2","-movflags","+faststart",
         "-progress","pipe:1","-nostats",str(out)]
    proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
    last=-1.0;lines=[]
    assert proc.stdout is not None
    for raw in proc.stdout:
        line=raw.strip();lines.append(line)
        if len(lines)>30:lines.pop(0)
        if line.startswith("out_time_us="):
            try:
                seconds=int(line.split("=",1)[1])/1_000_000
                percent=max(0.0,min(100.0,seconds/max(0.1,total)*100.0))
                if percent-last>=0.5:
                    last=percent
                    _episode_progress(out,85.0+0.15*percent,
                                      f"encoding AAC music bed {seconds/60:.1f}/{total/60:.1f} min")
            except (ValueError,ZeroDivisionError):
                pass
    code=proc.wait()
    if code:
        raise RuntimeError(f"music bed encode failed: {' | '.join(lines[-12:])}")
    _episode_progress(out,100.0,"music bed encoded and ready")


def _ffmpeg_mix(cues:list[dict],out:Path,total:float)->dict:
    if not cues:raise RuntimeError("music planner produced no cues")
    work=out.parent/"music_build"
    cue_dir=work/"cues";cue_dir.mkdir(parents=True,exist_ok=True)
    chunk_dir=work/"chunks";chunk_dir.mkdir(parents=True,exist_ok=True)
    _episode_progress(out, 0.0, f"preparing {len(cues)} matched music cues")
    built=[]
    for i,cue in enumerate(cues):
        source=Path(cue["source_path"])
        dest=cue_dir/f"cue_{i:04d}.wav"
        gain=float(cue.get("gain_db",0.0))
        clip=float(cue["source_clip_seconds"])
        start=float(cue["source_start_seconds"])
        filt=(f"aresample=48000,aformat=sample_fmts=s32:channel_layouts=stereo,"
              f"volume={gain:.4f}dB,apad=pad_dur=0.20,atrim=duration={clip:.6f},asetpts=PTS-STARTPTS")
        cue_fp=hashlib.sha256(json.dumps({"v":2,"source":_music_artifact_stamp(source),"start":start,
             "clip":clip,"gain":gain,"filter":filt},sort_keys=True).encode()).hexdigest()
        if _music_receipt_current(dest,cue_fp,clip):
            built.append(dest)
            print(f"[MUSIC CUE CACHE] {i+1}/{len(cues)} reused {dest.name}",flush=True)
        else:
            cmd=[FFMPEG,"-y","-v","error","-ss",f"{start:.6f}","-i",str(source),"-t",f"{clip:.6f}","-vn","-af",filt,
                 "-c:a","pcm_s24le","-ar","48000","-ac","2",str(dest)]
            p=subprocess.run(cmd,capture_output=True,text=True)
            if p.returncode:raise RuntimeError(f"cue trim failed ({source.name} @ {start:.2f}s): {(p.stderr or '')[-800:]}")
            actual=_duration(dest)
            if abs(actual-clip)>0.05:raise RuntimeError(f"cue {i} duration mismatch: {actual:.3f}s vs {clip:.3f}s")
            _write_music_receipt(dest,cue_fp,actual)
            built.append(dest)
            print(f"[MUSIC] cue {i+1}/{len(cues)} {source.name} @ {start:.1f}s for {clip:.1f}s",flush=True)
        _episode_progress(out, 5.0 + 30.0*(i+1)/len(cues), f"music cue audio {i+1}/{len(cues)}")
    fade=f"acrossfade=d={CROSSFADE:.3f}:c1=tri:c2=tri"
    current=built
    level=0
    total_joins=max(1,len(built)-1);join_done=0;last_report=-1
    while len(current)>1:
        next_level=[]
        for start in range(0,len(current),2):
            if start+1>=len(current):
                next_level.append(current[start]);continue
            left,right=current[start],current[start+1]
            dest=chunk_dir/f"join_{level:02d}_{len(next_level):04d}.wav"
            expected=_duration(left)+_duration(right)-CROSSFADE
            join_fp=hashlib.sha256(json.dumps({"v":2,"left":_music_artifact_stamp(left),"right":_music_artifact_stamp(right),
                "crossfade":CROSSFADE,"filter":fade},sort_keys=True).encode()).hexdigest()
            if _music_receipt_current(dest,join_fp,expected):
                next_level.append(dest)
            else:
                graph=f"[0:a][1:a]{fade}[m]"
                gf=dest.with_suffix(".filter.txt");gf.write_text(graph,encoding="utf-8")
                p=subprocess.run([FFMPEG,"-y","-v","error","-i",str(left),"-i",str(right),"-filter_complex_script",str(gf),
                                  "-map","[m]","-c:a","pcm_s24le","-ar","48000","-ac","2",str(dest)],capture_output=True,text=True)
                gf.unlink(missing_ok=True)
                if p.returncode:raise RuntimeError(f"music crossfade failed at join {level}: {(p.stderr or '')[-800:]}")
                _write_music_receipt(dest,join_fp,_duration(dest))
                next_level.append(dest)
            join_done+=1
            pct=int(20*join_done/total_joins)
            if pct>last_report:
                last_report=pct
                stage_pct=35.0+50.0*join_done/total_joins
                _episode_progress(out,stage_pct,f"5-second music crossfades {join_done}/{total_joins}")
        current=next_level;level+=1
    final_pcm=current[0]
    pcm_duration=_duration(final_pcm)
    if abs(pcm_duration-total)>0.12:
        raise RuntimeError(f"music timeline assembly duration {pcm_duration:.3f}s != episode {total:.3f}s")
    # Final compact bed retained with the episode; cue WAVs and PCM joins are
    # temporary because the selection plan is sufficient to rebuild them.
    out.parent.mkdir(parents=True,exist_ok=True)
    _encode_music_bed(final_pcm,out,total)
    actual=_duration(out)
    if abs(actual-total)>0.15:raise RuntimeError(f"encoded music bed duration {actual:.3f}s != episode {total:.3f}s")
    # Decoding the final bed is part of the gate, not inferred from ffmpeg exit.
    p=subprocess.run([FFMPEG,"-v","error","-i",str(out),"-f","null","-"],capture_output=True,text=True)
    if p.returncode:raise RuntimeError(f"music bed decode verification failed: {(p.stderr or '')[-800:]}")
    shutil.rmtree(work,ignore_errors=True)
    return {"duration_seconds":actual,"pcm_temporary_duration_seconds":pcm_duration,"codec":"aac","bitrate":320000,
            "sample_rate":48000,"channels":2,"crossfade_seconds":CROSSFADE,"cue_count":len(cues)}

def validate_plan(ep:Path,manifest:dict|None=None)->dict:
    plan_path=ep/"music_selection_plan.json";bed=ep/"music_timeline.m4a"
    if not plan_path.is_file() or not bed.is_file():return {"ok":False,"reason":"plan or music bed missing"}
    try:
        plan=json.loads(plan_path.read_text(encoding="utf-8"))
        if plan.get("algorithm")!="audiomuse-clap-deterministic-v1":return {"ok":False,"reason":"unexpected algorithm"}
        if plan.get("crossfade_seconds")!=CROSSFADE:return {"ok":False,"reason":"crossfade is not 5 seconds"}
        if not plan.get("analysis_complete") or not plan.get("cues"):return {"ok":False,"reason":"analysis or cue plan incomplete"}
        expected=float(plan.get("timeline_duration_seconds") or 0)
        actual=_duration(bed)
        if expected<=0 or abs(actual-expected)>0.15:return {"ok":False,"reason":f"bed duration {actual:.3f}s vs {expected:.3f}s"}
        if manifest is not None:
            textmap=_manifest_text(ep);expected_hash=_timeline_hash(manifest,textmap)
            if expected_hash!=plan.get("timeline_fingerprint"):return {"ok":False,"reason":"timeline or narration text changed"}
        else:expected_hash=plan.get("timeline_fingerprint")
        analysis=json.loads(ANALYSIS_PATH.read_text(encoding="utf-8"))
        if not analysis.get("complete") or analysis.get("inventory_fingerprint")!=plan.get("analysis_fingerprint"):
            return {"ok":False,"reason":"track analysis stale"}
        if len(plan["cues"])!=int(plan.get("cue_count") or 0):return {"ok":False,"reason":"cue count mismatch"}
        seen={i for c in plan["cues"] for i in c.get("timeline_indices",[])}
        all_assigned=(manifest is None or seen==set(range(len(manifest.get("timeline",[])))))
        if not all_assigned:return {"ok":False,"reason":"not all timeline entries have music assignment"}
        for cue in plan["cues"]:
            src=Path(cue["source_path"])
            if not src.is_file():return {"ok":False,"reason":f"source track missing: {src.name}"}
            if float(cue["source_start_seconds"])+float(cue["source_clip_seconds"])>float(cue["source_duration_seconds"])+0.06:
                return {"ok":False,"reason":f"cue exceeds source bounds: {src.name}"}
        categories=set()
        for cue in plan["cues"]:
            categories.add(cue.get("category"))
            categories.update(_category({"kind":kind}) for kind in cue.get("timeline_categories",[]))
        expected_cats=set(plan.get("required_categories",[]))
        missing=expected_cats-categories
        if missing:return {"ok":False,"reason":f"required segment music missing: {sorted(missing)}"}
        return {"ok":True,"bed":str(bed),"actual_duration_seconds":actual,
                "expected_duration_seconds":expected,"timeline_fingerprint":plan["timeline_fingerprint"],
                "cue_count":len(plan["cues"]),"unique_tracks":len({c["filename"] for c in plan["cues"]}),
                "categories":sorted(categories),"all_timeline_segments_assigned":all_assigned,
                "source_bounds_verified":True,"crossfade_seconds":CROSSFADE,
                "analysis_fingerprint":plan["analysis_fingerprint"]}
    except Exception as exc:
        return {"ok":False,"reason":str(exc)}

def build_episode_music(ep:Path,manifest:dict|None=None,force:bool=False)->dict:
    ep=Path(ep)
    if manifest is None:manifest=json.loads((ep/"render_manifest.json").read_text(encoding="utf-8"))
    if not ANALYSIS_PATH.is_file():raise FileNotFoundError(f"AudioMuse track analysis missing: {ANALYSIS_PATH}")
    analysis=json.loads(ANALYSIS_PATH.read_text(encoding="utf-8"))
    if not analysis.get("complete") or not analysis.get("tracks"):raise RuntimeError("AudioMuse track analysis is incomplete")
    textmap=_manifest_text(ep);fingerprint=_timeline_hash(manifest,textmap)
    plan_path=ep/"music_selection_plan.json";bed=ep/"music_timeline.m4a"
    # New unpublished episode runs always create their own music bed. A resume
    # may only reuse a fully fingerprint-valid same-episode result when the
    # caller explicitly opts in; production defaults to a fresh adaptive render.
    if force or os.environ.get("DRS_MUSIC_ALLOW_VALID_RESUME") != "1":
        _episode_progress(bed,0.0,"forcing episode-specific adaptive music build")
    else:
        if not force and plan_path.exists() and bed.exists():
            try:
                prior=json.loads(plan_path.read_text(encoding="utf-8"))
                if prior.get("timeline_fingerprint")==fingerprint and prior.get("analysis_fingerprint")==analysis.get("inventory_fingerprint") and prior.get("episode")==manifest.get("episode"):
                    valid=validate_plan(ep,manifest)
                    if valid.get("ok"):
                        _episode_progress(bed,100.0,f"reused verified same-episode music bed ({valid.get('cue_count')} cues)")
                        return {"plan":str(plan_path),"bed":str(bed),**valid,"reused":True}
            except Exception:pass
    _episode_progress(bed,0.0,"building context-matched music cue plan")
    items=_prepare_items(ep,manifest,textmap)
    min_track=min(float(t["duration_seconds"]) for t in analysis["tracks"])
    max_hold=min(85.0,max(10.0,min_track-CROSSFADE))
    blocks=_group_music_blocks(items,min_track)
    # The blocks are already ≤ max_hold; retaining a clear bound makes the
    # source-selection invariant explicit and easy to test.
    for b in blocks:
        if b["duration"]>max_hold+0.01:raise RuntimeError(f"music cue exceeds shortest-track cap: {b['label']}")
    stats=_score_stats(analysis);uses=Counter();group_uses=Counter();offset_uses=defaultdict(list);previous=None
    selected=[];timeline_total=sum(float(x["duration"]) for x in items)
    required_clip=[float(b["duration"])+(CROSSFADE if i<len(blocks)-1 else 0.0) for i,b in enumerate(blocks)]
    for i,(block,clip_len) in enumerate(zip(blocks,required_clip)):
        pick=_select_cue(block,analysis["tracks"],stats,uses,group_uses,offset_uses,previous,clip_len)
        track=pick["track"];cand=pick["candidate"]
        peak=float(track["audiomuse"].get("sample_peak_dbfs",0.0) or 0.0)
        gain=max(0.0,min(12.0,-peak))
        record={"cue_index":i,"label":block["label"],"category":block["category"],"timeline_categories":block["categories"],
                "timeline_indices":block["timeline_indices"],"story":block["story"],"emotion":block["emotion"],
                "emotion_counts":_emotion(block.get("text", ""))[1],"text_sha256":_sha(block.get("text", "")),
                "timeline_start_seconds":round(block["start_seconds"],6),"timeline_end_seconds":round(block["end_seconds"],6),
                "hold_seconds":round(block["duration"],6),"source_path":track["path"],"filename":track["filename"],
                "creation_order":track["creation_order"],"pair_group":track["pair_group"],"pair_slot":track["pair_slot"],
                "source_duration_seconds":track["duration_seconds"],"source_start_seconds":round(cand["source_start_seconds"],6),
                "source_clip_seconds":round(clip_len,6),"source_window_start_seconds":cand["window_start_seconds"],
                "source_marker":cand["marker"],"source_sample_rms_dbfs":cand["rms_dbfs"],
                "long_intro_avoided":cand["long_intro_avoided"],"gain_db":round(gain,4),
                "crossfade_in_seconds":CROSSFADE if i>0 else 0.0,"crossfade_out_seconds":CROSSFADE if i<len(blocks)-1 else 0.0,
                "target_prompt_ids":pick["target_ids"],"match_scores":{"combined":pick["score"],"clap_normalized":cand["clap_score"],
                "filename_semantics":cand["filename_match_score"],"energy_fit":cand["energy_match_score"],"structure":cand["structure_score"]},
                "clap_window_scores":cand["clap_scores"],"reason":f"{block['category']} + {block['emotion']}; source window scored against AudioMuse CLAP and filename/pair semantics"}
        selected.append(record);uses[track["filename"]]+=1;group_uses[track["pair_group"]]+=1
        offset_uses[track["filename"]].append(cand["source_start_seconds"])
        previous={"filename":track["filename"],"pair_group":track["pair_group"],"emotion":block["emotion"]}
        print(f"[MUSIC PLAN] {i+1}/{len(blocks)} {block['category']} / {block['emotion']} -> #{track['creation_order']:02d} {track['filename']} @ {cand['source_start_seconds']:.1f}s",flush=True)
        plan_stride=max(1,len(blocks)//20)
        if (i+1)%plan_stride==0 or i+1==len(blocks):
            _episode_progress(bed,5.0*(i+1)/len(blocks),f"context-matched cues {i+1}/{len(blocks)}")
    covered={i for c in selected for i in c["timeline_indices"]}
    if covered!=set(range(len(items))):raise RuntimeError("music plan omitted at least one timeline segment")
    categories=[_category(x) for x in items]
    required_categories=sorted(set(categories))
    plan={"schema_version":1,"algorithm":"audiomuse-clap-deterministic-v1","episode":manifest.get("episode"),
          "timeline_fingerprint":fingerprint,"timeline_duration_seconds":round(timeline_total,6),
          "analysis_path":str(ANALYSIS_PATH),"analysis_fingerprint":analysis["inventory_fingerprint"],
          "analysis_complete":analysis.get("complete",False),"audiomuse_commit":analysis.get("audiomuse",{}).get("commit"),
          "crossfade_seconds":CROSSFADE,"minimum_cue_seconds":MIN_CUE_SECONDS,
          "shortest_track_seconds":min_track,"longest_track_seconds":max(t["duration_seconds"] for t in analysis["tracks"]),
          "maximum_hold_seconds_from_shortest_track":max_hold,"required_categories":required_categories,
          "carryover_rule":"merge adjacent comments + thoughts + Synctoon transition; otherwise each intro/title/body/transition/outro gets a context-matched cue; 5s crossfades between cue regions",
          "source_order_rule":"source creation order is st_ctime_ns; preserve consecutive pairs and pair slots in every cue record",
          "segment_group_count":len(blocks),"cue_count":len(selected),"unique_source_tracks":len({x['filename'] for x in selected}),
          "tracks_reused":{k:v for k,v in uses.items() if v>1},"cues":selected,
          "generated_utc":dt.datetime.now(dt.timezone.utc).isoformat()}
    _atomic_json(plan_path,plan)
    audio_evidence=_ffmpeg_mix(selected,bed,timeline_total)
    plan["music_bed"]={"path":str(bed),**audio_evidence}
    _atomic_json(plan_path,plan)
    valid=validate_plan(ep,manifest)
    if not valid.get("ok"):raise RuntimeError(f"generated music plan failed validation: {valid.get('reason')}")
    return {"plan":str(plan_path),"bed":str(bed),**valid,"reused":False}

def main()->int:
    ap=argparse.ArgumentParser()
    ap.add_argument("--episode",required=True)
    ap.add_argument("--force",action="store_true")
    ap.add_argument("--dry-run",action="store_true")
    args=ap.parse_args();ep=Path(args.episode)
    manifest=json.loads((ep/"render_manifest.json").read_text(encoding="utf-8"))
    if args.dry_run:
        analysis=json.loads(ANALYSIS_PATH.read_text(encoding="utf-8"));items=_prepare_items(ep,manifest,_manifest_text(ep));blocks=_group_music_blocks(items,min(t["duration_seconds"] for t in analysis["tracks"]))
        print(json.dumps({"episode":manifest.get("episode"),"timeline_items":len(items),"blocks":len(blocks),"duration_seconds":sum(x["duration"] for x in items),"blocks_preview":[{k:b[k] for k in ("label","category","emotion","duration","timeline_indices")} for b in blocks]},indent=2));return 0
    result=build_episode_music(ep,manifest,args.force)
    print(json.dumps(result,indent=2));return 0

if __name__=="__main__":
    raise SystemExit(main())

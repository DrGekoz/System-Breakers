"""Remove Reddit post-link prose from TTS and rebuild affected audio with Higgs.

Each affected clip is re-synthesised through ``tts_client`` with the register
that matches its segment name, so a rebuilt story sentence keeps the story
delivery instead of silently losing its vocal events.
"""
import argparse, hashlib, json, re, subprocess
from pathlib import Path

import tts_client

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

LINK_SENTENCE = re.compile(r"(?:here\s+is\s+)?the\s+link\s+to\s+(?:the\s+)?(?:previous|original)\s+post\s*:?\s*https?://\S*", re.I)
URL = re.compile(r"https?://\S+", re.I)

def sanitize(text):
    text = LINK_SENTENCE.sub("", text or "")
    # Catch link-label variants even when punctuation/URL formatting differs.
    text = re.sub(r"(?:link\s+to\s+(?:the\s+)?(?:previous|original)\s+post)\s*:?\s*https?://\S*", "", text, flags=re.I)
    text = URL.sub("", text)
    return re.sub(r"\s+", " ", text).strip()

def dur(p):
    return float(subprocess.check_output([FFPROBE,"-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",str(p)],text=True).strip())

def rebuild(ep, stem, paths, out):
    lst=out.with_suffix(".concat.txt")
    lst.write_text("\n".join("file '"+str(Path(p).resolve()).replace("'","'\\''")+"'" for p in paths),encoding="utf8")
    subprocess.run([FFMPEG,"-y","-v","error","-f","concat","-safe","0","-i",str(lst),"-ar","48000","-ac","1",str(out)],check=True)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("episode_dir"); a=ap.parse_args(); ep=Path(a.episode_dir)
    mp=ep/"tts_manifest.json"; m=json.loads(mp.read_text(encoding="utf8")); changed=[]
    for p in m["parts"]:
        old=p.get("text",""); new=sanitize(old)
        if new==old: continue
        if not new: raise RuntimeError(f"sanitization removed entire TTS part: {p.get('tts_path')}")
        txt=Path(p["text_path"]); wav=Path(p["tts_path"]); txt.write_text(new,encoding="utf8")
        tts_client.synthesize(new, wav, voice=m["voice_reference"],
                              emotion_style=tts_client.register_for(wav.name), force=True)
        p["text"]=new; p["sha256"]=hashlib.sha256(new.encode()).hexdigest(); p["duration"]=round(dur(wav),3); changed.append(p)
    if not changed:
        print("[TTS LINKS] no affected parts"); return
    # Rebuild each affected authoritative stem from its sentence WAVs.
    for stem in sorted({Path(p["tts_path"]).name.rsplit("_s",1)[0] for p in changed}):
        parts=[p for p in m["parts"] if Path(p["tts_path"]).name.rsplit("_s",1)[0]==stem]
        paths=[p["tts_path"] for p in sorted(parts,key=lambda x:int(x.get("sentence_index",0)))]
        out=ep/"tts"/f"{stem}_authoritative.wav"; rebuild(ep,stem,paths,out)
    mp.write_text(json.dumps(m,indent=2,ensure_ascii=False),encoding="utf8")
    print("[TTS LINKS] regenerated",len(changed),"parts")
    for p in changed: print(p["tts_path"])

if __name__=="__main__": main()

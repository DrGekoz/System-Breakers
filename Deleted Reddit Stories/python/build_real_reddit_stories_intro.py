import subprocess
import sys
from pathlib import Path

B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories')
sys.path.insert(0,str(B/'python'))
import tts_client
from tts_sentence_utils import normalize_tts_text

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

voice=B/'../voice_refs/split_node_joe_williams.wav'
script=B/'docs/REAL-REDDIT-STORIES-INTRO-SCRIPT.txt'
cache=B/'cache/opening'; cache.mkdir(parents=True, exist_ok=True)
text_wav=cache/'real_reddit_stories_intro_voice.wav'
intro_video=B/'rendered_video/Deleted_Reddit_Stories_Intro_1440p.mp4'
music=B/'cache/music/Suspense_INTRO.mp3'
out=B/'rendered_video/Deleted_Reddit_Stories_Real_Reddit_Stories_Intro_1440p.mp4'
# One Higgs call for the whole linked-real intro, read in the story register.
spoken,_rules=normalize_tts_text(script.read_text(encoding='utf-8'))
(cache/'real_reddit_stories_intro_spoken.txt').write_text(spoken,encoding='utf-8')
tts_client.synthesize(spoken,text_wav,voice=voice,emotion_style='story',force=True,timeout=900,min_bytes=1000)
tts_client.verify_clip(spoken,text_wav)
# Reuse the approved intro visuals, replace the narration and bed for linked-real episodes.
cmd=[FFMPEG,'-y','-v','error','-i',str(intro_video),'-i',str(text_wav),'-stream_loop','-1','-i',str(music),'-filter_complex','[1:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[v];[2:a]volume=-18dB,aresample=48000[m];[v][m]amix=inputs=2:duration=first:dropout_transition=3,alimiter=limit=0.98[a]','-map','0:v','-map','[a]','-c:v','copy','-c:a','aac','-b:a','192k','-ar','48000','-shortest',str(out)]
subprocess.run(cmd,check=True,timeout=900)
print(out)

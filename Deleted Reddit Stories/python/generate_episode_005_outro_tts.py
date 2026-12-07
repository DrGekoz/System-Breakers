import subprocess,sys
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
sys.path.insert(0,str(Path(__file__).parent)); from tts_sentence_utils import split_tts_sentences
EP=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_005'); T=EP/'tts'; voice=Path(r'F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav'); text=(EP/'outro_transcript.txt').read_text(); paths=[]
for i,s in enumerate(split_tts_sentences(text),1):
 s=s.strip(); txt=T/f'outro_s{i:03d}.txt'; wav=T/f'outro_s{i:03d}.wav'; txt.write_text(s,encoding='utf8');
 if not wav.exists() or wav.stat().st_size<10000: subprocess.run(['curl','-sS','--fail','--retry','3','--retry-delay','2','-X','POST','http://127.0.0.1:8769/tts','-F',f'text=<{txt}','-F',f'voice_wav=@{voice}','-o',str(wav)],check=True,timeout=1200)
 paths.append(wav)
c=T/'outro_concat.txt'; c.write_text('\n'.join("file '%s'"%p.resolve().as_posix() for p in paths),encoding='utf8'); subprocess.run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(c),'-ar','48000','-ac','1',str(T/'outro_authoritative.wav')],check=True); print('outro tts ready')

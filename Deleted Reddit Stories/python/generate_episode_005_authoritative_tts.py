import hashlib,json,subprocess,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from tts_sentence_utils import split_tts_sentences

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); EP=BASE/'episodes/episode_005'; TTS=EP/'tts'; TTS.mkdir(exist_ok=True); VOICE=Path(r'F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav')
manifest={'episode':5,'source_mode':'linked-real','voice_reference':str(VOICE),'parts':[],'comments':[]}
LINK_RE=__import__('re').compile(r"(?:here\s+is\s+)?the\s+link\s+to\s+(?:the\s+)?(?:previous|original)\s+post\s*:?\s*https?://\S*",__import__('re').I)
def sanitize_tts(text):
 text=LINK_RE.sub('',text or '')
 text=__import__('re').sub(r'https?://\S*','',text,flags=__import__('re').I)
 return __import__('re').sub(r'\s+',' ',text).strip(' ,;:-')
def duration(p): return float(subprocess.check_output([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(p)],text=True).strip())
def render(text,stem,kind,story):
 chunks=split_tts_sentences(text)
 paths=[]; total=0
 for i,s in enumerate(chunks,1):
  s=sanitize_tts(s.strip())
  if not any(c.isalnum() for c in s): continue
  txt=TTS/f'{stem}_s{i:03d}.txt'; wav=TTS/f'{stem}_s{i:03d}.wav'; txt.write_text(s,encoding='utf-8')
  if not wav.exists() or wav.stat().st_size<10000:
   subprocess.run(['curl','-sS','--fail','--retry','3','--retry-delay','2','-X','POST','http://127.0.0.1:8769/tts','-F',f'text=<{txt}','-F',f'voice_wav=@{VOICE}','-o',str(wav)],check=True,timeout=1200)
  d=duration(wav); total+=d; paths.append(wav)
  manifest['parts'].append({'kind':kind,'story':story,'sentence_index':i,'text':s,'text_path':str(txt),'tts_path':str(wav),'duration':round(d,3),'sha256':hashlib.sha256(s.encode()).hexdigest()})
 out=TTS/f'{stem}_authoritative.wav'; concat=TTS/f'{stem}_concat.txt'; concat.write_text('\n'.join("file '%s'"%p.resolve().as_posix().replace("'","'\\''") for p in paths),encoding='utf8')
 subprocess.run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(concat),'-ar','48000','-ac','1',str(out)],check=True)
 return out
for n in (1,2,3):
 text=(EP/f'story_{n:02d}_transcript.txt').read_text(encoding='utf8'); render(text,f'story_{n:02d}','story',n)
 c=(EP/f'story_{n:02d}_comments_transcript.txt').read_text(encoding='utf8')
 if c.strip(): render(c,f'comments_{n:02d}','comments',n)
(EP/'tts_manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding='utf8')
print('[DONE]',len(manifest['parts']),'sentence clips')

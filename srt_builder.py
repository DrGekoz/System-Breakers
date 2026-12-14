from pathlib import Path
import json, re, subprocess

def _duration(path):
    r=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True)
    try:return max(float(r.stdout.strip()),0.1)
    except:return 1.0

def _ts(v):
    ms=int(round(v*1000)); h=ms//3600000; ms%=3600000; m=ms//60000; ms%=60000; s=ms//1000; ms%=1000
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'

def generate_srt_from_paragraphs(paragraph_dir, tts_dir, output):
    paras=sorted(Path(paragraph_dir).glob('p*.txt'),key=lambda p:int(re.search(r'\d+',p.stem).group()))
    wavs=sorted(Path(tts_dir).glob('p*_*.wav'),key=lambda p:tuple(map(int,re.findall(r'\d+',p.stem))))
    lines=[]; t=0.0; idx=1
    for i,p in enumerate(paras):
        text=p.read_text(encoding='utf-8').strip()
        if not text: continue
        group=[w for w in wavs if int(re.search(r'p(\d+)',w.stem).group(1))==int(re.search(r'\d+',p.stem).group())]
        d=sum(_duration(w) for w in group) or max(1.0,len(text.split())/2.5)
        lines.append(f'{idx}\n{_ts(t)} --> {_ts(t+d)}\n{text}\n'); idx+=1; t+=d
    Path(output).write_text('\n'.join(lines),encoding='utf-8'); return output

def generate_srt_from_narration_map(narration_map, tts_dir, output, clip_starts=None):
    """Build native YouTube SRT from Crayon Lore's ordered narration map.

    The map keys are intentionally canonicalised because older episodes use
    unpadded keys (``0``) while audio files use padded names (``00``).
    """
    data=json.loads(Path(narration_map).read_text(encoding='utf-8'))
    if isinstance(data, dict):
        items=sorted(((int(k), str(v)) for k,v in data.items()), key=lambda x:x[0])
    else:
        items=[(i, str(v.get('text',v.get('narration',''))) if isinstance(v,dict) else str(v)) for i,v in enumerate(data or [])]
    starts=list(clip_starts or []); lines=[]; cursor=0.0
    for out_idx,(n,text) in enumerate(items,1):
        text=' '.join(text.split())
        if not text: continue
        wav=Path(tts_dir)/f'narration_{n:02d}.wav'
        if not wav.is_file():
            candidates=sorted(Path(tts_dir).glob(f'narration_{n:02d}*.wav'))
            wav=next((p for p in candidates if 'chunk' not in p.name and 'silence' not in p.name), wav)
        start=starts[n] if n < len(starts) else cursor
        end=start+(_duration(wav) if wav.is_file() else max(1.0,len(text.split())/2.5))
        lines.append(f'{out_idx}\n{_ts(start)} --> {_ts(end)}\n{text}\n')
        cursor=end
    Path(output).write_text('\n'.join(lines),encoding='utf-8'); return output

def upload_srt_to_youtube(srt_path, video_id, credentials):
    # HARD RULE (Joe, 2026-12-05): never upload a caption track on any YouTube
    # upload, for any channel. YouTube's own auto-captions are the only captions.
    # The SRT is still generated for local burn-in; it is simply never pushed.
    print('  [captions] skipped: YouTube auto-captions are used on every channel')
    return False


def _upload_srt_to_youtube_legacy(srt_path, video_id, credentials):
    try:
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
        youtube=build('youtube','v3',credentials=credentials)
        body={'snippet':{'videoId':video_id,'language':'en','name':'English','isDraft':False}}
        youtube.captions().insert(part='snippet',body=body,media_body=MediaFileUpload(str(srt_path),mimetype='application/x-subrip')).execute()
        print(f'  [captions] uploaded {Path(srt_path).name}')
        return True
    except Exception as e:
        print(f'  [captions] upload failed: {e}')
        return False

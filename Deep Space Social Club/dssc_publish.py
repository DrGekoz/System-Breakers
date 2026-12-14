"""DSSC YouTube/Discord publisher.

The caller must run the DSSC upload preflight first and persist approval in
publishing/upload_preflight.json. This module never bypasses that gate.
"""
from __future__ import annotations
import argparse, json, os, re, subprocess, sys, time
from pathlib import Path

HERE=Path(__file__).resolve().parent
PARENT=HERE.parent
if str(PARENT) not in sys.path: sys.path.insert(0,str(PARENT))

import requests
from metadata_builder import validate as validate_metadata
from cross_channel_descriptions import (
    full_length_description_for_pipeline,
    tags_for_pipeline,
)
from youtube_reauth import ensure_youtube_creds

CREDENTIALS=Path.home()/'.youtube-upload-credentials.json.dssc'
CLIENT_DIR=HERE
CHANNEL='Deep Space Social Club'
DEFAULT_DISCORD_CHANNELS=['1542520389194875011','1542520521290162256']

def load_json(path,default=None):
    try: return json.loads(Path(path).read_text(encoding='utf-8'))
    except Exception: return default if default is not None else {}

def contract_assets(ep):
    d=load_json(Path(ep)/'episode.json',{}); v=d.get('visuals') or {}; ver=d.get('verification') or {}
    def pick(value,fallback):
        p=Path(str(value or fallback)); return p if p.is_absolute() else Path(ep)/p
    return d,pick(ver.get('final_video'),'dssc_final.mp4'),pick(v.get('thumbnail') or v.get('hero'),'hero.png')

def youtube_tracklist(d):
    rows=(d.get('mix') or {}).get('chapters') or []
    if not rows: raise RuntimeError('DSSC track timing chapter manifest is missing')
    def sec(v):
        b=[int(x) for x in str(v).split(':')]; return b[-1]+60*b[-2]+(3600*b[-3] if len(b)==3 else 0)
    out=[]
    for i,row in enumerate(rows,1):
        t=max(0,sec(row.get('timestamp','0:00'))); out.append(f'Track {i}: {row.get("title") or row.get("name") or f"Track {i}"} - {t//60}:{t%60:02d}')
    return 'Tracklist:\n'+'\n'.join(out)

def metadata(ep,d):
    m=d.get('metadata') or load_json(Path(ep)/'metadata.json',{}) or load_json(Path(ep)/'metadata'/'youtube.json',{})
    if not m: raise RuntimeError('DSSC metadata is missing')
    m['tags']=tags_for_pipeline('deep-space-social-club',tags=m.get('tags'),context=f"{m.get('title','')}\n{m.get('description','')}")
    # YouTube rejects keyword payloads over 500 characters.
    safe=[]; used=0
    for tag in m['tags']:
        tag=' '.join(str(tag).replace(',', ' ').split())
        if tag and len(tag)<=30 and used + len(tag) + (1 if safe else 0) <= 480:
            safe.append(tag); used += len(tag) + (1 if len(safe)>1 else 0)
    m['tags']=safe[:12]
    m['description']=full_length_description_for_pipeline(m.get('description',''),'deep-space-social-club',tags=m['tags'],context=m.get('title',''))
    required='Download high quality audio files here!\nhttps://ko-fi.com/deepspacesocialclub/shop'
    credit='Produced, Mixed and Mastered by Deep Space Social Club'
    if required not in m['description']: m['description']=m['description'].rstrip()+'\n\n'+required
    if credit not in m['description']: m['description']=m['description'].rstrip()+'\n\n'+credit
    m['description']=m['description']+'\n\n'+youtube_tracklist(d)
    validate_metadata(m,ep)
    return m

def srt_from_chapters(ep,d):
    rows=(d.get('mix') or {}).get('chapters') or []
    if not rows: raise RuntimeError('DSSC chapter manifest is missing')
    def seconds(value):
        bits=[int(x) for x in str(value).split(':')]
        return bits[-1]+60*bits[-2]+3600*bits[-3] if len(bits)==3 else bits[-1]+60*bits[-2]
    def stamp(value):
        total=max(0,int(round(float(value)))); return f'{total//3600:02d}:{(total%3600)//60:02d}:{total%60:02d},000'
    audio=(d.get('mix') or {}).get('audio')
    duration=float((d.get('mix') or {}).get('actual_duration_seconds') or (d.get('mix') or {}).get('actual_target_seconds') or 0)
    if not duration and audio and Path(audio).is_file():
        probe=subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(audio)],text=True,timeout=30); duration=float(probe.strip())
    if duration<=0: raise RuntimeError('Measured DSSC mix duration is missing')
    valid_rows=[row for row in rows if row.get('timestamp')]
    starts=[max(0.0,float(seconds(row['timestamp']))) for row in valid_rows]
    if any(start>=duration for start in starts): raise RuntimeError('DSSC chapter starts exceed measured mix duration')
    if any(b<=a for a,b in zip(starts,starts[1:])): raise RuntimeError('DSSC chapter timestamps are not strictly increasing')
    out=[]
    for i,row in enumerate(valid_rows,1):
        start=starts[i-1]; end=starts[i] if i<len(starts) else duration
        end=min(duration,max(start+1.0,end))
        out.append(f'{i}\n{stamp(start)} --> {stamp(end)}\n{row.get("title",f"Track {i}")}\n')
    p=Path(ep)/'publishing'/'chapters.srt'; p.parent.mkdir(parents=True,exist_ok=True); p.write_text('\n'.join(out),encoding='utf-8'); return p

def prepare_thumbnail(source,ep):
    from PIL import Image
    src=Path(source); out=Path(ep)/'publishing'/'thumbnail.jpg'; out.parent.mkdir(parents=True,exist_ok=True)
    im=Image.open(src).convert('RGB'); quality=92
    while quality>=45:
        im.save(out,'JPEG',quality=quality,optimize=True,progressive=True)
        if out.stat().st_size<=2_000_000: return out
        quality-=5
    raise RuntimeError(f'thumbnail remains over 2 MB: {out.stat().st_size}')

def _headers(token): return {'Authorization':f'Bearer {token}'}


def upload_resumable(video,meta,creds):
    size=video.stat().st_size
    body={'snippet':{'title':str(meta['title']),'description':str(meta['description']),'tags':meta.get('tags') or [],'categoryId':str(meta.get('category_id','24'))},'status':{'privacyStatus':meta.get('privacy','public'),'selfDeclaredMadeForKids':bool(meta.get('made_for_kids',False)),'embeddable':True}}
    init=requests.post('https://www.googleapis.com/upload/youtube/v3/videos',params={'uploadType':'resumable','part':'snippet,status'},headers={**_headers(creds.token),'Content-Type':'application/json','X-Upload-Content-Length':str(size),'X-Upload-Content-Type':'video/mp4'},json=body,timeout=30)
    if init.status_code in (401,403): raise RuntimeError(f'youtube_auth_failed_{init.status_code}')
    init.raise_for_status(); location=init.headers.get('Location')
    if not location: raise RuntimeError('YouTube did not return resumable upload URL')
    offset=0; chunk_size=8*1024*1024; response=None
    with video.open('rb') as fh:
        while offset<size:
            fh.seek(offset); chunk=fh.read(min(chunk_size,size-offset)); end=offset+len(chunk)-1
            for attempt in range(10):
                try:
                    response=requests.put(location,headers={'Content-Length':str(len(chunk)),'Content-Range':f'bytes {offset}-{end}/{size}'},data=chunk,timeout=300)
                    if response.status_code in (200,201): offset=size; break
                    if response.status_code==308:
                        match=re.search(r'bytes=0-(\d+)',response.headers.get('Range',''))
                        offset=int(match.group(1))+1 if match else end+1; break
                    if response.status_code>=500 and attempt<3: time.sleep(2**attempt); continue
                    response.raise_for_status()
                except requests.RequestException:
                    # Recover the acknowledged range before retrying a chunk.
                    try:
                        probe=requests.put(location,headers={'Content-Length':'0','Content-Range':f'bytes */{size}'},data=b'',timeout=30)
                        if probe.status_code==308:
                            match=re.search(r'bytes=0-(\d+)',probe.headers.get('Range',''))
                            if match: offset=int(match.group(1))+1; break
                    except requests.RequestException: pass
                    if attempt>=3: raise
                    time.sleep(2**attempt)
            print(f'[YT] upload {min(offset,size)}/{size}',flush=True)
    if not response or response.status_code not in (200,201): raise RuntimeError('YouTube upload did not complete')
    return response.json()['id']

def upload_thumbnail(video_id,thumbnail,creds):
    r=requests.post('https://www.googleapis.com/upload/youtube/v3/thumbnails/set',params={'videoId':video_id},headers={**_headers(creds.token),'Content-Type':'image/jpeg'},data=thumbnail.read_bytes(),timeout=120)
    r.raise_for_status(); return True

def upload_caption(video_id,srt,creds):
    # HARD RULE (Joe, 2026-12-05): never upload a caption track on any YouTube
    # upload. YouTube's auto-captions are the only captions.
    print('  [captions] skipped: YouTube auto-captions are used')
    return False


def _upload_caption_legacy(video_id,srt,creds):
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    youtube=build('youtube','v3',credentials=creds)
    body={'snippet':{'videoId':video_id,'language':'en','name':'English','isDraft':False}}
    youtube.captions().insert(part='snippet',body=body,media_body=MediaFileUpload(str(srt),mimetype='application/x-subrip')).execute()
    return True

def clean_discord_description(description):
    """Keep description and tags, truncate before Discord/community content."""
    text=str(description or '').replace('\r\n','\n').replace('\r','\n')
    lines=[]; seen=set()
    for line in text.split('\n'):
        low=line.strip().lower()
        if ('discord.gg/' in low or 'discord.com/invite/' in low or
            low.startswith('join the crayon diet discord') or low in ('discord:', 'community:')):
            break
        if low.startswith('support the channel') or 'ko-fi.com/deepspacesocialclub' in low:
            continue
        if line.strip().lower() in seen: continue
        if line.strip(): seen.add(line.strip())
        lines.append(line)
    return '\n'.join(lines).strip()


def announce(video_id,meta):
    for env_file in (HERE/'.env', PARENT/'.env', PARENT/'Consciousness Protocol'/'.env'):
        if env_file.is_file():
            for line in env_file.read_text(encoding='utf-8',errors='ignore').splitlines():
                if '=' in line and not line.lstrip().startswith('#'):
                    k,v=line.split('=',1); os.environ.setdefault(k.strip(),v.strip().strip('"').strip("'"))
    token=os.getenv('DSSC_DISCORD_BOT_TOKEN')
    if not token: return {'sent':0,'status':'dssc_discord_token_missing'}
    channels=DEFAULT_DISCORD_CHANNELS
    url=f'https://youtu.be/{video_id}'
    content=clean_discord_description(meta.get('description',''))
    if url not in content: content=f'{content}\n\n{url}'.strip()
    if content.count(url)!=1: raise ValueError('DSSC Discord announcement must contain the video URL exactly once')
    audio='Download the high quality audio files here: https://ko-fi.com/deepspacesocialclub/shop'
    sent=0; statuses=[]
    for channel in channels:
        for kind,message in (('video',content),('audio',audio)):
            r=requests.post(f'https://discord.com/api/v10/channels/{channel}/messages',headers={'Authorization':f'Bot {token}','Content-Type':'application/json'},json={'content':message},timeout=30)
            statuses.append({'channel':channel,'kind':kind,'status_code':r.status_code,'message_id':r.json().get('id') if r.status_code in (200,201) else None})
            if r.status_code in (200,201): sent+=1
    return {'sent':sent,'channels':channels,'statuses':statuses}

def _state(ep,state,**extra):
    p=Path(ep)/'publishing'/'publish_state.json'; p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps({'state':state,'updated_at':time.time(),**extra},indent=2)+'\n',encoding='utf-8')

def publish(ep, skip_captions=False):
    ep=Path(ep); _state(ep,'running')
    try:
        gate=load_json(ep/'publishing'/'upload_preflight.json',{})
        if gate.get('upload_state')!='ready' or not (gate.get('checks') or {}).get('approval'):
            raise RuntimeError('DSSC upload approval gate has not passed')
        d,video,thumbnail=contract_assets(ep); m=metadata(ep,d)
        if not video.is_file() or not thumbnail.is_file(): raise RuntimeError('DSSC video or thumbnail missing')
        thumbnail=prepare_thumbnail(thumbnail,ep)
        creds=ensure_youtube_creds(CREDENTIALS,CLIENT_DIR,CHANNEL)
        if not creds: raise RuntimeError('YouTube credentials unavailable')
        _state(ep,'uploading',video=str(video))
        video_id=upload_resumable(video,m,creds)
        _state(ep,'thumbnail',video_id=video_id)
        # The multi-hour upload can outlive the access token. Refresh before
        # every post-upload API call rather than reusing the upload token.
        creds=ensure_youtube_creds(CREDENTIALS,CLIENT_DIR,CHANNEL)
        if not creds: raise RuntimeError('youtube_auth_failed_before_thumbnail')
        upload_thumbnail(video_id,thumbnail,creds)
        if skip_captions:
            srt=None
            _state(ep,'captions_skipped_with_user_authorization',video_id=video_id)
        else:
            srt=srt_from_chapters(ep,d); _state(ep,'captions',video_id=video_id)
            creds=ensure_youtube_creds(CREDENTIALS,CLIENT_DIR,CHANNEL)
            if not creds: raise RuntimeError('youtube_auth_failed_before_captions')
            upload_caption(video_id,srt,creds)
        _state(ep,'announcing',video_id=video_id)
        disc=announce(video_id,m)
        result={'video_id':video_id,'url':f'https://youtu.be/{video_id}','thumbnail':str(thumbnail),'captions':str(srt),'discord':disc,'published_at':time.time()}
        (ep/'publishing'/'publish_result.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
        _state(ep,'complete',**result); return result
    except Exception as exc:
        _state(ep,'failed',error_type=type(exc).__name__,error=str(exc)[:500]); raise

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--episode',required=True); ap.add_argument('--skip-captions',action='store_true'); a=ap.parse_args(); print(json.dumps(publish(a.episode,skip_captions=a.skip_captions),indent=2))
if __name__=='__main__': main()

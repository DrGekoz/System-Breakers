import json,os
from pathlib import Path
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from google.auth.transport.requests import Request
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); E=B/'episodes/episode_002'
c=json.load(open(os.path.expanduser('~/.youtube-upload-credentials.json'))); creds=Credentials(c['access_token'],refresh_token=c['refresh_token'],token_uri=c['token_uri'],client_id=c['client_id'],client_secret=c['client_secret'],scopes=c['scopes'])
if creds.expired: creds.refresh(Request())
y=build('youtube','v3',credentials=creds); m=json.load(open(E/'metadata.json'))
body={'snippet':{'title':m['title'],'description':m['description'],'tags':m['tags'],'categoryId':'24','defaultLanguage':'en'},'status':{'privacyStatus':'public','selfDeclaredMadeForKids':False}}
media=MediaFileUpload(str(E/'deleted_reddit_stories_episode_002.mp4'),chunksize=16*1024*1024,resumable=True,mimetype='video/mp4'); req=y.videos().insert(part='snippet,status',body=body,media_body=media); r=None
import time
while r is None:
 try:
  st,r=req.next_chunk()
 except Exception as exc:
  print(f'[RETRY] {type(exc).__name__}: {exc}',flush=True)
  time.sleep(10)
  continue
 if st: print(f'[UPLOAD] {st.progress()*100:.1f}%',flush=True)
vid=r['id']; print('[VIDEO]',vid,flush=True)
th=y.thumbnails().set(videoId=vid,media_body=MediaFileUpload(str(E/'thumbnail.png'),mimetype='image/png')).execute(); print('[THUMB]',bool(th.get('items')),flush=True)
(E/'youtube_upload.json').write_text(json.dumps({'video_id':vid,'url':'https://youtu.be/'+vid},indent=2),encoding='utf-8')

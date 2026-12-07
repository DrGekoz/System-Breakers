import json,os
from pathlib import Path
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from google.auth.transport.requests import Request
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); E=B/'episodes/episode_003'; c=json.load(open(os.path.expanduser('~/.youtube-upload-credentials.json'))); creds=Credentials(c['access_token'],refresh_token=c['refresh_token'],token_uri=c['token_uri'],client_id=c['client_id'],client_secret=c['client_secret'],scopes=c['scopes']);
if creds.expired: creds.refresh(Request())
y=build('youtube','v3',credentials=creds); meta=json.load(open(E/'metadata.json')); body={'snippet':{'title':meta['title'],'description':meta['description'],'tags':['scary stories','horror stories','creepy stories','original horror','dark stories'],'categoryId':'24','defaultLanguage':'en'},'status':{'privacyStatus':'public','selfDeclaredMadeForKids':False}}
media=MediaFileUpload(str(E/'Deleted_Reddit_Stories_Episode_003_verified_final.mp4'),chunksize=8*1024*1024,resumable=True,mimetype='video/mp4'); req=y.videos().insert(part='snippet,status',body=body,media_body=media); r=None
while r is None:
 st,r=req.next_chunk()
 if st: print(f'[UPLOAD] {st.progress()*100:.1f}%',flush=True)
vid=r['id']; print('[VIDEO]',vid); thumb=y.thumbnails().set(videoId=vid,media_body=MediaFileUpload(str(E/'thumbnail_final.jpg'),mimetype='image/jpeg')).execute(); got=y.videos().list(part='snippet,status,contentDetails',id=vid).execute(); assert got.get('items') and got['items'][0]['snippet']['title']==meta['title']; (E/'youtube_upload_final.json').write_text(json.dumps({'video_id':vid,'url':'https://youtu.be/'+vid,'thumbnail_set':True,'thumbnail':thumb},indent=2)); print('[VERIFIED] https://youtu.be/'+vid)

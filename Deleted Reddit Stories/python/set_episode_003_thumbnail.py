import json,os
from pathlib import Path
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
E=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_003'); c=json.load(open(os.path.expanduser('~/.youtube-upload-credentials.json'))); creds=Credentials(c['access_token'],refresh_token=c['refresh_token'],token_uri=c['token_uri'],client_id=c['client_id'],client_secret=c['client_secret'],scopes=c['scopes']); y=build('youtube','v3',credentials=creds); vid='D_hBzPOTA2o'; r=y.thumbnails().set(videoId=vid,media_body=MediaFileUpload(str(E/'thumbnail.jpg'),mimetype='image/jpeg')).execute(); got=y.videos().list(part='snippet,status',id=vid).execute(); assert got.get('items'); (E/'youtube_upload.json').write_text(json.dumps({'video_id':vid,'url':'https://youtu.be/'+vid,'thumbnail_set':True,'thumbnail_response':r},indent=2)); print('[VERIFIED] https://youtu.be/'+vid, r)

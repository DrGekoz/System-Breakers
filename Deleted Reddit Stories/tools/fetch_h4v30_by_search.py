#!/usr/bin/env python
import urllib.request, json, re

def fetch(url, retries=3):
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={'User-Agent': 'DRS-bot/1.0'})
        try:
            return json.loads(urllib.request.urlopen(req, timeout=60).read())
        except Exception as e:
            if attempt == retries - 1:
                return None
            time.sleep(2)
    return None

# Try Arctic Shift's /api/posts/search with q=H4V30N1YH311
url = 'https://arctic-shift.photon-reddit.com/api/posts/search?subreddit=TalesFromTheCreeps&q=H4V30N1YH311&limit=200'
data = fetch(url)
if data and data.get('data'):
    posts = data['data']
    print(f'Found {len(posts)} posts by searching q=H4V30N1YH311')
    for p in posts:
        title = p.get('title','').replace('\n',' ')[:70]
        pid = p.get('id','')
        author = p.get('author','')
        print(f'  {pid} (u/{author}): {title}')
else:
    print('Search failed or no results')
    if data:
        print('response keys:', list(data.keys()))
        print('data len:', len(data.get('data',[])))

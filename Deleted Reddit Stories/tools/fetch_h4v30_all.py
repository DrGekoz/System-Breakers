#!/usr/bin/env python
import urllib.request, json, time

def fetch_page(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'DRS-bot/1.0'})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=60).read())
    except Exception as e:
        print(f'  ERROR {url}: {e}')
        return None

# Arctic Shift user submissions endpoint
url = 'https://arctic-shift.photon-reddit.com/api/user/H4V30N1YH311/submissions'
data = fetch_page(url)
if data:
    print('keys:', list(data.keys()) if isinstance(data, dict) else f'list len {len(data)}')
    if isinstance(data, dict):
        # Could be {"data": [...], "metadata": {...}}
        posts = data.get('data', [])
        print(f'posts: {len(posts)}')
        for p in posts[:25]:
            print(f'  {p.get("id","")}: {p.get("title","")[:60]} (r/{p.get("subreddit","")})')
    else:
        print(f'posts: {len(data)}')
        for p in data[:25]:
            print(f'  {p.get("id","")}: {p.get("title","")[:60]} (r/{p.get("subreddit","")})')

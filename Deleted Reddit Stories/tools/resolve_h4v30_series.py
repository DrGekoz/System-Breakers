#!/usr/bin/env python
import urllib.request, json, re
from datetime import datetime

def get_post(pid):
    url = 'https://arctic-shift.photon-reddit.com/api/posts/ids?ids=t3_' + pid
    req = urllib.request.Request(url, headers={'User-Agent': 'DRS-bot/1.0'})
    data = json.loads(urllib.request.urlopen(req, timeout=60).read())
    return data['data'][0] if data.get('data') else None

def resolve_shortlink(code):
    """Resolve a Reddit /s/XXXX shortlink to its final /comments/PID/ URL."""
    url = 'https://www.reddit.com/s/' + code
    req = urllib.request.Request(url, headers={'User-Agent': 'DRS-bot/1.0'})
    # Don't follow redirect manually; read the Location header
    try:
        resp = urllib.request.urlopen(req, timeout=30)
        return resp.geturl()
    except urllib.error.HTTPError as e:
        return e.headers.get('Location', '')

# The 16 rewritten God of Hunger parts (shortlink codes)
codes = ['M6Fq4kcpGj','kOIHc5TSak','ofNz1lzZx6','chZS0ca2vO','Wa1Du5zBR7',
         'fZdNakP8lB','SIWQ0stMAR','wrbawEV5UZ','GW73Yinpo7','Oer7GSKHXU',
         '0W2PCTUBR3','QmcIwgtKtj','SGXEDqlI0Z','ZHczN2sUxm','ws6CEwhdQB']

print('Total parts:', len(codes))
for code in codes:
    url = resolve_shortlink(code)
    m = re.search(r'/comments/([a-z0-9]+)', url)
    pid = m.group(1) if m else '?'
    post = get_post(pid) if pid != '?' else None
    title = post.get('title', 'N/A')[:60] if post else 'FETCH ERROR'
    print(f'  /s/{code} -> {pid} : {title}')

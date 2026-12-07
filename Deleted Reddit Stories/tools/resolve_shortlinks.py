#!/usr/bin/env python
import urllib.request, json, re

def resolve_via_reddit_json(code):
    """Try Reddit's .json endpoint which may follow the redirect."""
    url = f'https://www.reddit.com/s/{code}.json'
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (DRS-bot)'})
    try:
        resp = urllib.request.urlopen(req, timeout=15)
        final = resp.geturl()
        m = re.search(r'/comments/([a-z0-9]+)', final)
        return m.group(1) if m else None
    except Exception:
        return None

def resolve_via_pushshift(code):
    """Try pushshift to find the post by its Reddit short URL."""
    url = f'https://api.pushshift.io/reddit/submission/search?url=www.reddit.com/s/{code}&limit=1'
    req = urllib.request.Request(url, headers={'User-Agent': 'DRS-bot/1.0'})
    try:
        resp = urllib.request.urlopen(req, timeout=15)
        data = json.loads(resp.read())
        posts = data.get('data', [])
        if posts:
            return posts[0].get('id')
    except Exception:
        return None
    return None

codes = ['M6Fq4kcpGj','kOIHc5TSak','ofNz1lzZx6','chZS0ca2vO','Wa1Du5zBR7',
         'fZdNakP8lB','SIWQ0stMAR','wrbawEV5UZ','GW73Yinpo7','Oer7GSKHXU',
         '0W2PCTUBR3','QmcIwgtKtj','SGXEDqlI0Z','ZHc2N2sUxm','ws6CEwhdQB']
for c in codes:
    pid = resolve_via_pushshift(c)
    print(f'  /s/{c} -> {pid or "FAILED"} (pushshift)')

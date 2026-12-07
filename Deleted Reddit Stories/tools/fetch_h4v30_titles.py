#!/usr/bin/env python
import urllib.request, json, time

def get_post(pid):
    url = 'https://arctic-shift.photon-reddit.com/api/posts/ids?ids=t3_' + pid
    req = urllib.request.Request(url, headers={'User-Agent': 'DRS-bot/1.0'})
    try:
        data = json.loads(urllib.request.urlopen(req, timeout=60).read())
        return data['data'][0] if data.get('data') else None
    except Exception as e:
        return None

pids = ['1rogrh5','1rparn3','1rq6jce','1s1013p','1sjqx1v','1t5dk69','1t6aavq',
        '1rkyo2o','1rrbh67','1rt9wpp','1scn1wz','1tdglie','1tpdsge','1sd3xyk',
        '1t793ww','1u5te8o','1wjpdjm','1w0qgdj','1uis3mz','1uox3hr','1uy2bd5','1vywkf4']

print(f'Fetching {len(pids)} posts...')
for pid in pids:
    p = get_post(pid)
    if p:
        title = p['title'].replace('\n',' ')[:70]
        print(f'  {pid}: {title} (r/{p["subreddit"]})')
    else:
        print(f'  {pid}: FETCH ERROR')
    time.sleep(1)

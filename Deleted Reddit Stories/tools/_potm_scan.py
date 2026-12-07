import json, urllib.request, urllib.parse, time

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
BASE = 'https://creepypasta.fandom.com/api.php'

def api(params):
    params['format'] = 'json'
    params['formatversion'] = '2'
    url = BASE + '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def cat_members(cat):
    out, cont = [], {}
    while True:
        p = {'action':'query','list':'categorymembers','cmtitle':'Category:'+cat,'cmlimit':'500'}
        p.update(cont)
        d = api(p)
        out += [m['title'] for m in d.get('query',{}).get('categorymembers',[])]
        cont = d.get('continue',{})
        if not cont: break
    return out

potm = cat_members('PotM')
spot = cat_members('Spotlighted Pastas')
print('PotM total:', len(potm), '| Spotlighted:', len(spot))

def word_counts(titles):
    res = {}
    for i in range(0, len(titles), 20):
        batch = titles[i:i+20]
        d = api({'action':'query','prop':'extracts','explaintext':'1','titles':'|'.join(batch)})
        for p in d.get('query',{}).get('pages',[]):
            txt = p.get('extract','')
            res[p['title']] = len(txt.split())
        time.sleep(0.15)
    return res

wc = word_counts(potm)
THRESH = 6750  # 45 min at 150wpm
qual = [(t,w) for t,w in wc.items() if w >= THRESH]
qual.sort(key=lambda x:-x[1])
print('\nPotM >= 45min (%d words):' % THRESH, len(qual))
for t,w in qual:
    print(f'  {w:>6}w  ~{w*0.4/60:.0f}m  {t}')

# save
json.dump({'potm':potm,'spotlighted':spot,'word_counts':wc}, open('/tmp/potm_data.json','w'))
print('\nsaved /tmp/potm_data.json')

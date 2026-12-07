import json, urllib.request, urllib.parse, time, re, html

UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
BASE='https://creepypasta.fandom.com/api.php'

def api(p):
    p['format']='json'; p['formatversion']='2'
    url=BASE+'?'+urllib.parse.urlencode(p)
    req=urllib.request.Request(url, headers={'User-Agent':UA})
    return json.load(urllib.request.urlopen(req, timeout=30))

def cat_members(cat):
    out, cont = [], {}
    while True:
        p={'action':'query','list':'categorymembers','cmtitle':'Category:'+cat,'cmlimit':'500'}
        p.update(cont)
        d=api(p)
        out += [m['title'] for m in d.get('query',{}).get('categorymembers',[])]
        cont=d.get('continue',{})
        if not cont: break
    return out

def fetch_batch(titles):
    """Return {title: (wikitext, plain_words)} for a batch."""
    res={}
    d=api({'action':'query','prop':'revisions','titles':'|'.join(titles),'rvprop':'content','rvslots':'main'})
    for p in d.get('query',{}).get('pages',[]):
        t=p.get('title')
        if 'revisions' not in p:
            res[t]=(None,0)  # missing/redirect
            continue
        c=p['revisions'][0]['slots']['main']['content']
        # strip wiki markup crudely for word count: remove templates, files, links
        plain=re.sub(r'\{\{[^}]*\}\}',' ',c)
        plain=re.sub(r'\[\[File:[^\]]*\]\]',' ',plain)
        plain=re.sub(r'\[\[[^\]]*\|([^\]]*)\]\]',r'\1',plain)  # piped links keep label
        plain=re.sub(r'\[\[([^\]]*)\]\]',r'\1',plain)
        plain=re.sub(r'<[^>]*>',' ',plain)
        plain=re.sub(r"''+",'',plain)
        plain=html.unescape(plain)
        words=len(plain.split())
        res[t]=(c,words)
    return res

potm=cat_members('PotM')
spot=cat_members('Spotlighted Pastas')
all_titles=list(dict.fromkeys(potm+spot))
print('unique titles:', len(all_titles))

data={}
for i in range(0,len(all_titles),20):
    batch=all_titles[i:i+20]
    try:
        data.update(fetch_batch(batch))
    except Exception as e:
        print('ERR batch',i,e)
    time.sleep(0.12)

# filter: keep only real stories with word counts
stories=[]
for t,(c,w) in data.items():
    if c and w>0:
        stories.append({'title':t,'words':w,'wikitext_chars':len(c),
                        'is_potm':t in potm,'is_spotlighted':t in spot,
                        'url':'https://creepypasta.fandom.com/wiki/'+urllib.parse.quote(t.replace(' ','_'))})

stories.sort(key=lambda x:-x['words'])
print('\nTOTAL valid stories:', len(stories))
THRESH=6750  # 45min
print('>= 45min (%dw):'%THRESH, sum(1 for s in stories if s['words']>=THRESH))
print('>= 30min (%dw):'%4500, sum(1 for s in stories if s['words']>=4500))
print('>= 20min (%dw):'%3000, sum(1 for s in stories if s['words']>=3000))
print()
print('TOP 25 longest:')
for s in stories[:25]:
    print(f"  {s['words']:>6}w ~{s['words']*0.4/60:>4.0f}m  {'PotM' if s['is_potm'] else 'SPL'}  {s['title']}")

json.dump(stories, open('/tmp/fandom_stories.json','w'), indent=1)
print('\nsaved /tmp/fandom_stories.json')

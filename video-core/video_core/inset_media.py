"""Evidence-bound optional inset assets for the three motion-first shows."""
from __future__ import annotations

from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
import json
import re
import subprocess
import sys
from urllib.parse import urlparse

from PIL import Image
import requests

from . import config
from .assets import AssetScraper, Candidate, Entry, slugify
from .audio_class import AudioClass, ClipAudioClassifier
from .timeline import VisualCandidate
from .motion_first import contains_mention, enhance_prompt, needs_enhancement


def _safe_repo(url: str) -> tuple[str, str] | None:
    p = urlparse(url)
    parts = p.path.strip('/').split('/')
    if p.scheme == 'https' and p.netloc == 'github.com' and len(parts) == 2 and all(re.fullmatch(r'[A-Za-z0-9_.-]+', x) for x in parts):
        return parts[0], parts[1]
    return None


def readme_assets(scraper: AssetScraper, entry: Entry, out: Path):
    """Never pull the repository's page chrome or social-preview image."""
    if not _safe_repo(entry.url):
        return []
    return scraper.collect(entry, out, limit=4, readme_only=True)


def _json_get(session, url, **params):
    r = session.get(url, params=params, timeout=12)
    r.raise_for_status()
    return r.json()


def person_photo(name: str, out: Path, session: requests.Session | None = None) -> VisualCandidate | None:
    """Use the image of the exact-title human article, not image-search affinity."""
    session = session or requests.Session()
    session.headers.update({'User-Agent':'GEKZVideoSources/1.0 (https://github.com/DrGekoz)'})
    try:
        result = _json_get(session,'https://en.wikipedia.org/w/api.php',action='query',format='json',formatversion=2,
                           titles=name, prop='pageimages|pageprops|info', piprop='original', inprop='url', redirects=1)
        page = result['query']['pages'][0]
        if page.get('missing') or page['title'].casefold() != name.casefold():
            return None
        qid = page['pageprops']['wikibase_item']
        if not re.fullmatch(r'Q\d+', qid):
            return None
        entity = _json_get(session,f'https://www.wikidata.org/wiki/Special:EntityData/{qid}.json')['entities'][qid]
        p31 = entity.get('claims', {}).get('P31', [])
        if not any(x.get('mainsnak', {}).get('datavalue', {}).get('value', {}).get('id') == 'Q5' for x in p31):
            return None
        url = page['original']['source']
        if urlparse(url).netloc != 'upload.wikimedia.org':
            return None
        scraper = AssetScraper(session=session)
        out.mkdir(parents=True,exist_ok=True)
        record = scraper._download(Candidate(url, 'person', name, page['fullurl'], True),out,1,Entry(qid,name,page['fullurl']))
        if record:
            return VisualCandidate(record.path,'person',name,subject=name,source_url=url,page_url=page['fullurl'])
    except (KeyError, IndexError, ValueError, OSError, requests.RequestException):
        return None
    return None


def _image_size(file: Path) -> tuple[int,int]:
    with Image.open(file) as im:
        im.verify()
    with Image.open(file) as im:
        return im.size


def codex_art(prompt: str, directory: Path, ref: Path | None = None) -> Path:
    directory.mkdir(parents=True,exist_ok=True)
    digest = sha256(prompt.encode()+(ref.read_bytes() if ref else b'')).hexdigest()[:20]
    dest=directory/f'art_{digest}.png'
    if dest.is_file():
        _image_size(dest)
        return dest
    wrapper = config.IMAGE_WRAPPER
    check = subprocess.run([sys.executable,str(wrapper),'--check'],capture_output=True,text=True,timeout=25)
    if check.returncode or 'Sunburst listed: True' not in check.stdout:
        raise RuntimeError('CLIProxyAPI Sunburst image route is unavailable')
    stage=directory/f'.stage_{digest}'; stage.mkdir(exist_ok=True)
    cmd=[sys.executable,str(wrapper),prompt,'--model','gpt-image-2.5-sunburst','--quality','max','--opaque','--size','1536x1024','-n','candidate','-o',str(stage)]
    if ref:
        _image_size(ref)
        cmd += ['-r',str(ref.resolve())]
    original=set(stage.glob('*.png'))
    r=subprocess.run(cmd,capture_output=True,text=True,timeout=420)
    fresh=set(stage.glob('*.png'))-original
    if r.returncode or len(fresh)!=1:
        raise RuntimeError(f'Codex image generation did not return one new raster (exit {r.returncode})')
    p=fresh.pop(); size=_image_size(p)
    if needs_enhancement(*size):
        raise RuntimeError(f'Codex image is below the usable resolution: {size}')
    p.replace(dest)
    dest.with_suffix('.json').write_text(json.dumps({'prompt':prompt,'size':size,'reference':str(ref) if ref else None,'requested_model':'gpt-image-2.5-sunburst','requested_quality':'max'},indent=2),encoding='utf-8')
    return dest


def polish(inset: VisualCandidate, directory: Path) -> VisualCandidate:
    if inset.is_video or not needs_enhancement(*_image_size(inset.path)):
        return inset
    return replace(inset,path=codex_art(enhance_prompt,directory,inset.path))


def editorial_plan(llm, show: str, transcript: str, directory: Path) -> list[dict]:
    """Choose a few real people or concept illustrations before starting Higgs."""
    key=sha256((show+'\0'+transcript).encode()).hexdigest()
    path=directory/'inset-editorial.json'
    if path.is_file():
        d=json.loads(path.read_text(encoding='utf-8'))
        if d.get('hash')==key: return d['rows']
    if show=='sauce':
        return []  # GitHub's own README is the sole authority here.
    result=llm.json_call('Choose occasional, strictly grounded editorial insets. Reply JSON only.',
        'Return {"insets":[{"type":"person" or "illustration","subject":"exact consecutive words in transcript","prompt":"for illustrations only"}]}. '
        'A person must be named in full, only when the story is meaningfully about them. No stock imagery. '
        + ('You may also choose explanatory stills (not documentary evidence) for unfamiliar concepts. Provide visual-only prompts with no text or named real people.' if show=='iceberg' else 'Only actual named people, never an illustration.')
        + '\nTranscript:\n'+transcript[:26000],temperature=0.2,max_tokens=900)
    rows=[]
    for item in (result.get('insets') or [])[:8]:
        if not isinstance(item,dict): continue
        s=str(item.get('subject','')).strip()
        t=item.get('type')
        if not s or len(s)>96 or not re.search(r'(?<!\w)'+re.escape(s)+r'(?!\w)',transcript,re.IGNORECASE): continue
        if t=='person' and 1<len(s.split())<=6:
            rows.append({'type':t,'subject':s})
        elif t=='illustration' and show=='iceberg' and item.get('prompt'):
            rows.append({'type':t,'subject':s,'prompt':str(item['prompt'])[:600]})
    path.write_text(json.dumps({'hash':key,'rows':rows},indent=2),encoding='utf-8')
    return rows


def collect_insets(entries: list[dict], editorial: list[dict], transcript: str, directory: Path) -> list[VisualCandidate]:
    directory.mkdir(parents=True,exist_ok=True)
    scraper=AssetScraper()
    classifier=ClipAudioClassifier()
    results=[]
    seen=set()
    for i,row in enumerate(entries):
        url=str(row.get('url',''))
        repo=_safe_repo(url)
        if not repo or repo in seen: continue
        seen.add(repo)
        repo_name=repo[1]
        title=str(row.get('title','')).strip()
        names=[repo_name,repo_name.replace('-',' ').replace('_',' '),title]
        name=next((n for n in names if n and contains_mention(transcript,n)),None)
        if not name: continue
        for item in readme_assets(scraper,Entry(str(i),title or name,url,kind='repo'),directory/f'repo_{i:02d}'):
            audio=classifier.classify(item.path) if item.is_video else None
            results.append(VisualCandidate(item.path,'readme',item.alt,item.is_video,item.duration_sec,audio,subject=name,source_url=item.url,page_url=item.page_url))
    for row in editorial:
        name=row['subject']
        if row['type']=='person':
            p=person_photo(name,directory/('person_'+slugify(name)))
            if p: results.append(p)
        else:
            # Deferred: choose sparse insets before spending a generation call.
            results.append(VisualCandidate(directory/('illustration_'+slugify(name)+'.png'),'illustration',row['prompt'],subject=name))
    serial=[{**asdict(c),'path':str(c.path)} for c in results]
    (directory/'insets.json').write_text(json.dumps(serial,indent=2),encoding='utf-8')
    return results

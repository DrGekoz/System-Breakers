"""Deterministic editorial scaffolding for the DeepSeek writer."""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil
import re
from difflib import SequenceMatcher
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Source:
    id: str
    url: str
    title: str
    summary: str
    tier: int | None
    words: int


LENSES = {
    'radio': 'Lead with what changed and why it matters now. Separate what the source reports from your take. Say who is affected and what is still unknown.',
    'sauce': 'Lead with the job the tool does. Explain how it fits a real workflow, the setup or constraints the README actually documents, and who should skip it. Never claim you ran it.',
    'iceberg': 'Climb from the familiar surface toward deeper tiers. Give unfamiliar terms a plain-English explanation. Label speculation and explain what is documented versus inferred.',
}


SOURCE_BANDS = {'radio':(5,8,270), 'sauce':(4,6,290), 'iceberg':(18,18,180)}


def source_plan(entries: list[dict], target_words: int, show: str, *, production=False) -> list[Source]:
    seen: set[tuple[str, str]] = set()
    selected = []
    for e in entries:
        url, title = str(e.get('url') or '').strip(), str(e.get('title') or '').strip()
        p = urlsplit(url)
        key = (p.netloc.lower(), p.path.rstrip('/').lower())
        if p.scheme != 'https' or not p.hostname or not title or key in seen:
            continue
        summary = ' '.join(str(e.get('summary') or '').split())[:3000]
        tier = e.get('tier')
        if production and (len(re.findall(r'\b\w+\b',summary)) < {'radio':55,'sauce':55,'iceberg':20}[show]
                           or (show=='iceberg' and tier not in range(1,6))):
            continue
        title_key = ' '.join(sorted(set(re.findall(r'[\w]+', title.casefold())) - {'a','an','the','and','in','of','to','for','on'}))
        if production and any(SequenceMatcher(None,title_key,x[4],autojunk=False).ratio() >= .82 for x in selected):
            continue
        if production and show == 'radio':
            broad = {'today','latest','could','really','means','first','about','people','shows','after','before','tech','report','comes','takes','world','company','market','technology','system','launch','review','update','using','build','wonder','think','research'}
            def anchors(key):
                return {w.rstrip('s') for w in key.split() if len(w) >= 5 and w.rstrip('s') not in broad}
            if any(len(anchors(title_key) & anchors(x[4])) >= 2 for x in selected):
                continue
        seen.add(key)
        selected.append((url, title, summary, tier, title_key))
    if not selected:
        raise ValueError('No usable source entries')
    if show == 'iceberg':
        selected.sort(key=lambda x: x[3] or 0)
    budget = max(1, round(target_words * .88))
    if production:
        minimum, maximum, capacity = SOURCE_BANDS[show]
        required = max(minimum, ceil(budget/capacity))
        if len(selected) < required or required > maximum:
            raise ValueError(f'{show} needs {required} distinct evidenced items for {target_words} words; found {len(selected)}, show cap {maximum}. Refusing filler.')
        if show == 'iceberg':
            tiers = {x[3] for x in selected}
            if tiers != set(range(1,6)):
                raise ValueError(f'Iceburg needs all five tiers; found {sorted(tiers)}')
            # Reserve at least one item per tier before filling the remaining slots.
            leaders = [next(x for x in selected if x[3] == tier) for tier in range(1,6)]
            selected = sorted(leaders + [x for x in selected if x not in leaders][:maximum-5], key=lambda x:x[3])
        else:
            selected = selected[:maximum]
    # Give larger slots to deeper, denser explanations only on Iceburg.
    weights = [1 + .18 * min(6, x[3] or 0) if show == 'iceberg' else 1 for x in selected]
    return [Source(f'S{i+1:02}', url, title, summary, tier, max(1, round(budget * weight / sum(weights))))
            for i, ((url, title, summary, tier, _), weight) in enumerate(zip(selected, weights))]


def decode_script(data: dict, plan: list[Source], target: int, minimum_coverage: float = .65, *, production=False) -> tuple[list[dict], int]:
    if not isinstance(data, dict):
        raise ValueError('script must be a JSON object')
    sources = {x.id: x for x in plan}
    used = set()
    seen = set()
    sentence_sets: list[set[tuple[str, ...]]] = []

    def clean(text):
        if not isinstance(text, str) or not text.strip():
            raise ValueError('blank or non-string narration')
        t = ' '.join(text.split())
        if re.search(r'https?://|```|^#{1,6}\s|^[-*]\s|\[[^\]]+\]', t):
            raise ValueError('narration contains a URL, markup or stage directions')
        k = ' '.join(re.findall(r"[\w']+", t.casefold()))
        if not k or k in seen:
            raise ValueError('empty or repeated narration paragraph')
        seen.add(k)
        if production:
            for sentence in re.split(r'(?<=[.!?])\s+',t):
                words = re.findall(r"[\w']+",sentence.casefold())
                if len(words) < 10:
                    continue
                grams = set(zip(words,words[1:],words[2:],words[3:]))
                if any(len(grams & prev)/min(len(grams),len(prev)) >= .78 for prev in sentence_sets):
                    raise ValueError('Repeated or lightly rephrased narration sentence')
                sentence_sets.append(grams)
        return t

    cold = clean(data.get('cold_open'))
    items = data.get('items')
    if not isinstance(items, list):
        raise ValueError('items must be a list')
    by_id = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('source_id'), str):
            raise ValueError('each item must have a source_id string')
        sid = item['source_id']
        if sid not in sources or sid in used:
            raise ValueError(f'unknown or repeated source_id {sid[:40]}')
        used.add(sid)
        src = sources[sid]
        paragraphs = item.get('paragraphs')
        if not isinstance(paragraphs, list) or not paragraphs:
            raise ValueError(f'{sid} needs narration paragraphs')
        cleaned = [clean(p) for p in paragraphs]
        words = sum(len(re.findall(r"\b[\w']+\b", p)) for p in cleaned)
        if production and not max(1,int(src.words*.55)) <= words <= round(src.words*1.38):
            raise ValueError(f'{sid} has {words} words against a {src.words}-word budget; add or remove source-backed detail, not filler')
        by_id[sid] = dict(kind='item', source_id=sid, url=src.url, title=src.title,
                          tier=src.tier, paragraphs=cleaned)
    sign = clean(data.get('sign_off'))
    if len(used) < max(1, ceil(len(plan)*minimum_coverage)):
        raise ValueError(f'covered {len(used)} of {len(plan)} sources; use at least {minimum_coverage:.0%}')
    blocks = [dict(kind='cold_open', title='Cold open', paragraphs=[cold]),
              *(by_id[s.id] for s in plan if s.id in by_id),
              dict(kind='sign_off', title='Sign off', paragraphs=[sign])]
    total = sum(len(re.findall(r"\b[\w']+\b", p)) for b in blocks for p in b['paragraphs'])
    lo, hi = max(1, int(target*.82)), max(1, round(target*1.18))
    if not lo <= total <= hi:
        raise ValueError(f'{total} spoken words; required {lo} to {hi}')
    return blocks, total

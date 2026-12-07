"""Export ready confessions batches into the canonical Episode Queue.txt.

Length and episode NUMBERING are not decided here. A ready batch's stories are
handed to `queue_admin.do_repack`, the single place that packs an episode to its
target runtime (~120m for confessions per Joe's 2026-10-09 rule) and numbers it.

The previous version wrote its own episode block and picked `max(queued)+1`
itself, which had two consequences worth remembering:

  * it wrote the queue with `newline='\\n'`, i.e. LF into a CRLF file, leaving the
    queue with mixed line endings that every later diff reported as noise;
  * it bypassed the length policy, so a large confessions batch could land as an
    arbitrarily long episode.

Both are impossible now: the only writer is `queue_admin.write_queue`.
"""
from __future__ import annotations
import json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / 'cache' / 'Episode Queue.txt'
BATCH = ROOT / 'cache' / 'confessions_episode_queue.json'
EPISODES = ROOT / 'episodes'

# MUST match `discover_confessions.py --min-words` (its CLI default). A mismatch
# lets a batch pass discovery and then fail export with "short or non-keyword story".
MIN_WORDS = 350


def _id(url):
    m = re.search(r'/comments/([^/]+)', str(url or ''))
    return m.group(1) if m else ''


def _clock(seconds):
    n = max(0, int(round(seconds)))
    return f"{n//60}m {n%60:02d}s"


def _ready_batches(qdata: dict) -> list[dict]:
    out = []
    for batch in qdata.get('episodes', []):
        if batch.get('status') != 'queued' or batch.get('canonical_episode'):
            continue
        stories = list(batch.get('stories') or [])
        if not stories:
            continue
        target_hours = float(batch.get('target_hours', 2))
        if sum(int(s.get('word_count', 0)) for s in stories) * 0.4 < target_hours * 3600:
            continue
        out.append(batch)
    return out


def export_ready(batch_path=BATCH, queue_path=QUEUE):
    """Move every READY confessions batch into the canonical queue. Returns a list
    of {'episode', 'stories', 'words'} for the batches that were exported."""
    import sys
    sys.path.insert(0, str(ROOT / 'python'))
    import queue_admin

    qpath = Path(queue_path)
    bpath = Path(batch_path)
    qdata = json.loads(bpath.read_text(encoding='utf-8'))
    ready = _ready_batches(qdata)
    if not ready:
        return []
    ready_keys = [frozenset(str(s.get('id') or '') for s in b.get('stories') or [])
                  for b in ready]

    # Revalidate every story against today's length/safety rules before export.
    items: list[dict] = []
    for batch in ready:
        for s in batch.get('stories') or []:
            if int(s.get('word_count', 0)) < MIN_WORDS or not s.get('keyword_hits'):
                raise ValueError(
                    'Refusing export: batch contains a short or non-keyword story '
                    f"({s.get('id')} {s.get('title')!r})")
            items.append({"author": str(s.get('author') or 'unknown').strip(),
                          "title": re.sub(r'\s+', ' ', str(s.get('title') or '')).strip(),
                          "url": str(s.get('url') or '').strip(),
                          "words": int(s['word_count'])})

    # Never re-export something the canonical queue or a published episode already has.
    canonical = queue_admin.episode_queue.load()
    known = {_id(i.get('url')) for its in canonical.values() for i in its}
    known |= {str(x) for x in queue_admin._published_ids()}
    dupes = sorted({_id(i['url']) for i in items} & known)
    if dupes:
        raise ValueError(f'Refusing export: story IDs already queued or published: {dupes}')

    result = queue_admin.do_repack(add_confession_items=items, apply=True, quiet=True)
    conf_eps = sorted(ep for ep, v in result['episodes'].items()
                      if v['kind'] == 'confessions_scraped')
    landed = conf_eps or []

    changed = []
    qdata = json.loads(bpath.read_text(encoding='utf-8'))
    for batch in qdata.get('episodes', []):
        key = frozenset(str(s.get('id') or '') for s in batch.get('stories') or [])
        if key not in ready_keys or batch.get('canonical_episode'):
            continue
        batch['status'] = 'exported'
        batch['canonical_episode'] = landed[-1] if landed else None
        batch['exported_utc'] = __import__('time').time()
        changed.append({"episode": batch['canonical_episode'],
                        "stories": len(key),
                        "words": sum(int(s.get('word_count', 0))
                                     for s in batch.get('stories') or [])})
    if changed:
        tmp = bpath.with_suffix(bpath.suffix + '.tmp')
        tmp.write_text(json.dumps(qdata, indent=2, ensure_ascii=False), encoding='utf-8')
        tmp.replace(bpath)
    return changed


if __name__ == '__main__':
    print(json.dumps(export_ready(), indent=2))

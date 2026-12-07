#!/usr/bin/env python
import sys, os, json
from pathlib import Path
sys.path.insert(0, 'python')
sys.path.insert(0, '../')
from drs_llm_config import configure_drs_llm
configure_drs_llm()

from h4v30_ingest import arctic_posts, story_item
from story_content_gate import _classify
from queue_admin import do_repack

posts = arctic_posts(['1wq1vr1', '1wq12rv'])
items = []
for p in posts.values():
    it = story_item(p)
    it['tier'] = 'user_direct_link'  # Joe's direct override
    items.append(it)

print(f'Built {len(items)} story items:')
for it in items:
    print(f'  {it["title"][:55]} by {it["author"]}')

# Classify both (bypasses stale cache - _classify goes straight to LLM)
for it in items:
    body = it.get('body', '')
    result = _classify(it, body)
    print(f'  CLASSIFIED: is_story={result["is_story"]} cat={result["category"]} identity={result["story_audit"]["story_audit"]["story_identity"] if "story_audit" in result else result.get("story_identity")}')

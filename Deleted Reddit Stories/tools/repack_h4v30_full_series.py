#!/usr/bin/env python
"""Restore H4V30 Full Series trees as standalone ordered episodes."""
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYSROOT = ROOT.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(SYSROOT))

# All local DRS text inference is pinned to the dynamically managed llama.cpp Gemma server.
from drs_llm_config import configure_drs_llm
config = configure_drs_llm()
if config.get("provider") != "llamacpp":
    raise RuntimeError(f"Expected custom DRS Gemma backend; got {config}")
os.environ.setdefault("DRS_FORCE_INCLUDE_POST_IDS",
    "1wq12rv 1rlltey 1rmnbx5 1rncopi 1ro6oiu 1rp11gu 1rqwdu1 1rspb83 "
    "1s1013p 1s5pso6 1sby3ss 1se8m7y 1sjqx1v 1t5dk69 1t6aavq 1ufcnvb "
    "1rogrh5 1rparn3 1rq6jce")

import episode_queue as EQ
import h4v30_ingest as H
import queue_admin as QA
import story_content_gate as SCG

GOD_ORDER = [
    "1rlltey", "1rmnbx5", "1rncopi", "1ro6oiu", "1rp11gu",
    "1rqwdu1", "1rspb83", "1s1013p", "1s5pso6", "1sby3ss",
    "1se8m7y", "1sjqx1v", "1t5dk69", "1t6aavq", "1ufcnvb",
]
WENDIGOON_ORDER = ["1rogrh5", "1rparn3", "1rq6jce"]
ALL_IDS = GOD_ORDER + WENDIGOON_ORDER

# Find what already exists in the queue; only fetch/add missing source posts.
queue = EQ.load()
present = set()
for items in queue.values():
    for item in items:
        match = __import__("re").search(r"/comments/([a-z0-9]+)", str(item.get("url") or ""), __import__("re").I)
        if match:
            present.add(match.group(1).lower())
missing = [pid for pid in ALL_IDS if pid not in present]
print(f"Current queue includes {len(ALL_IDS) - len(missing)}/{len(ALL_IDS)} indexed series posts; adding {len(missing)} missing.")

posts = []
if missing:
    url = "https://arctic-shift.photon-reddit.com/api/posts/ids?ids=" + ",".join("t3_" + pid for pid in missing)
    req = urllib.request.Request(url, headers={"User-Agent": "DRS-author-series-ingest/1.0"})
    payload = json.loads(urllib.request.urlopen(req, timeout=60).read().decode("utf-8"))
    by_id = {str(p.get("id", "")).lower(): p for p in payload.get("data", [])}
    absent = [pid for pid in missing if pid not in by_id]
    if absent:
        raise RuntimeError(f"Arctic Shift did not return required linked posts: {absent}")
    for pid in missing:
        post = by_id[pid]
        if str(post.get("author", "")).casefold() != "h4v30n1yh311":
            raise RuntimeError(f"Unexpected author for {pid}: {post.get('author')}")
        if not str(post.get("selftext") or post.get("body") or "").strip():
            raise RuntimeError(f"Story body missing for linked post {pid}")
        posts.append(post)

items = [H.story_item(p) for p in posts]
for item in items:
    item["tier"] = "h4v30n1yh311_full_series"

# Classify newly fetched entries through the selected Gemma model before mutation.
if items:
    accepted, stats = SCG.audit_items(items, {}, ROOT / "cache" / "story_content_audit.json")
    accepted_urls = {str(i.get("url") or "") for i in accepted}
    rejected = [i for i in items if str(i.get("url") or "") not in accepted_urls]
    print(f"Gemma story gate: accepted={len(accepted)}/{len(items)}, rejected={len(rejected)}")
    if rejected:
        raise RuntimeError("Not all index-linked story parts passed story eligibility; queue left unchanged.")

result = QA.do_repack(add_story_items=items or None, apply=True, quiet=False)
print("REPACK_RESULT", json.dumps({k: result.get(k) for k in ("episodes", "stories", "added", "removed") if k in result}, ensure_ascii=False))

# Verify the persisted queue has every indexed post exactly once and series isolation/order.
final = EQ.load()
positions = {}
for ep, ep_items in final.items():
    for item in ep_items:
        match = __import__("re").search(r"/comments/([a-z0-9]+)", str(item.get("url") or ""), __import__("re").I)
        if match:
            positions.setdefault(match.group(1).lower(), []).append((ep, item))
for label, ids in (("God of Hunger rewritten", GOD_ORDER), ("Wendigoon", WENDIGOON_ORDER)):
    missing_after = [pid for pid in ids if len(positions.get(pid, [])) != 1]
    eps = {positions[pid][0][0] for pid in ids if len(positions.get(pid, [])) == 1}
    if missing_after or len(eps) != 1:
        raise RuntimeError(f"{label} grouping failed; missing/duplicate={missing_after}, episode numbers={sorted(eps)}")
    ep = next(iter(eps))
    actual = [str(i.get("url", "")).split("/comments/")[-1].split("/")[0] for i in final[ep]
              if str(i.get("url", "")).split("/comments/")[-1].split("/")[0] in ids]
    if actual != ids:
        raise RuntimeError(f"{label} order mismatch in EP{ep}: {actual}")
    if len(final[ep]) != len(ids):
        raise RuntimeError(f"{label} series EP{ep} contains extra/missing stories: {len(final[ep])} total")
    print(f"VERIFIED {label}: EP{ep}, {len(ids)} posts, correct index order, no unrelated stories")

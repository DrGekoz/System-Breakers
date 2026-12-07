"""Episode-preserving DRS queue planner.

Keeps existing episode item sequences intact, permits only validated end-appends
that improve an under-target episode, removes only explicit confession tombstones,
and moves whole episode blocks into the three-class rotation.
"""
from __future__ import annotations

import re
import datetime
import json
from collections import Counter, defaultdict
from typing import Any

_POST_ID = re.compile(r"/comments/([a-z0-9]+)", re.I)


def _item_id(item: dict) -> str:
    url = str(item.get("url") or item.get("source_url") or item.get("permalink") or "").strip()
    match = _POST_ID.search(url)
    if match:
        return "reddit:" + match.group(1).lower()
    if url:
        return "url:" + url.rstrip("/").casefold()
    local = str(item.get("local") or item.get("story_id") or item.get("id") or "").strip()
    if local:
        return "local:" + local.casefold()
    raise RuntimeError(f"queue item has no stable source identifier: {item.get('title')!r}")


def _category(kind: str, theme: str, items: list[dict]) -> str:
    if str(kind).startswith("confessions"):
        return "confessions"
    if theme == "creepypasta_fandom_wiki" or any(
        x.get("source") == "creepypasta_fandom_wiki" or
        x.get("video_type") == "creepypasta_fandom_wiki" for x in items
    ):
        return "creepypasta"
    return "submitted"


def _rr_blocks(blocks: list[dict], first_category: str) -> list[dict]:
    """Order whole episode blocks; fail if a complete three-way cadence is impossible."""
    cycle = ["creepypasta", "confessions", "submitted"]
    if first_category not in cycle:
        raise RuntimeError(f"unknown next round-robin category: {first_category}")
    index = cycle.index(first_category)
    if len(blocks) % 3:
        raise RuntimeError(
            f"cannot complete the three-class rotation through queue tail: "
            f"{len(blocks)} movable episodes is not a multiple of three"
        )
    inventory: dict[str, list[dict]] = defaultdict(list)
    for block in blocks:
        inventory[block["category"]].append(block)
    for rows in inventory.values():
        rows.sort(key=lambda b: (b.get("old_number", 10**9), b.get("new_order", 10**9)))
    expected = Counter(cycle[(index + i) % 3] for i in range(len(blocks)))
    actual = Counter({key: len(value) for key, value in inventory.items()})
    if actual != expected:
        raise RuntimeError(
            "insufficient or imbalanced episode classes for a complete round-robin; "
            f"need {dict(expected)}, have {dict(actual)}. Queue left unchanged; "
            "scrape/verify enough missing-class episodes before applying."
        )
    ordered = []
    for i in range(len(blocks)):
        category = cycle[(index + i) % 3]
        ordered.append(inventory[category].pop(0))
    return ordered


def safe_repack(*, qa: Any, preamble: str, blocks_by_number: dict,
                data: dict[int, list[dict]], free: list[int], pinned: list[int],
                pools: dict[str, list[dict]], removed_conf: list[dict],
                stories_minutes: int, confessions_minutes: int, start: int,
                today: str, content_audit: dict, dropped: list[dict],
                proof_pending: list[dict], unproven: list[dict], bodies: dict,
                apply: bool, quiet: bool = False) -> dict:
    import episode_packer as PK
    import episode_queue as EQ
    import queue_order as QO
    import video_types as VT

    say = (lambda *args: None) if quiet else print
    recs = qa.receipts()

    # A pinned/building episode can only be retained at its current prefix position.
    queued_numbers = sorted(blocks_by_number)
    expected_pinned = queued_numbers[:len(pinned)]
    if sorted(pinned) != expected_pinned:
        raise RuntimeError(
            "a building/published episode is inside the movable queue; cannot renumber "
            "around it safely. Queue left unchanged."
        )
    if pinned and start != max(pinned) + 1:
        raise RuntimeError("start episode conflicts with pinned prefix; queue left unchanged")

    original_ids: dict[str, tuple[int, dict]] = {}
    existing_blocks: list[dict] = []
    for ep in sorted(free):
        items = list(data.get(ep) or [])
        if not items:
            raise RuntimeError(f"EP{ep} is empty; refusing to repack")
        for item in items:
            key = _item_id(item)
            if key in original_ids:
                raise RuntimeError(f"duplicate existing story source {key}; queue left unchanged")
            original_ids[key] = (ep, item)

    # Inputs have already passed the source, deletion, author-proof, content and ID gates.
    validated: dict[str, dict] = {}
    for group in pools.values():
        for item in group:
            key = _item_id(item)
            if key in validated:
                raise RuntimeError(f"duplicate validated source {key}; queue left unchanged")
            validated[key] = item

    deleted_ids = {_item_id(item) for item in removed_conf}
    current_items_by_ep: dict[int, list[dict]] = {}
    current_categories: dict[int, str] = {}
    current_themes: dict[int, str] = {}
    for ep in sorted(free):
        kind = EQ.episode_type(ep, qa.QUEUE)
        theme = EQ.episode_theme(ep, qa.QUEUE) or ""
        old_items = list(data.get(ep) or [])
        kept = []
        for item in old_items:
            key = _item_id(item)
            if key in deleted_ids and str(kind).startswith("confessions"):
                continue
            kept.append(item)  # preserve the exact existing item and its order
        current_items_by_ep[ep] = kept
        current_categories[ep] = _category(kind, theme, kept)
        current_themes[ep] = theme
        if kept:
            existing_blocks.append({"category": current_categories[ep], "items": kept,
                                    "old_number": ep, "kind": theme or kind,
                                    "existing": True})

    protected_ids = {_item_id(item) for ep in pinned for item in (data.get(ep) or [])}
    new_items = [item for key, item in validated.items()
                 if key not in original_ids and key not in protected_ids]
    for item in new_items:
        if item.get("source") != "creepypasta_fandom_wiki" and not str(item.get("video_type") or ""):
            match = _POST_ID.search(str(item.get("url") or ""))
            pid = match.group(1).lower() if match else ""
            item["video_type"] = VT.classify(item, bodies.get(pid, "") or item.get("body") or "")
    # Detect multipart relationships before appending or creating batches. A linked
    # series spanning separate pre-existing episodes is an integrity error, not a cue
    # to move story items between episodes.
    all_current = [it for ep in sorted(current_items_by_ep) for it in current_items_by_ep[ep]]
    queued_numbers = sorted(blocks_by_number)
    series_groups = QO.series_groups(all_current + new_items)
    old_ep_by_id = {_item_id(item): ep for ep, items in current_items_by_ep.items() for item in items}
    remaining = {_item_id(it): it for it in new_items}
    appended: list[dict] = []
    series_ids = {_item_id(it) for group in QO.series_groups(new_items) for it in group}
    for group in series_groups:
        old_pairs = [(old_ep_by_id[_item_id(it)], it) for it in group if _item_id(it) in old_ep_by_id]
        new_parts = [it for it in group if _item_id(it) not in old_ep_by_id]
        old_eps = {ep for ep, _ in old_pairs}
        if len(old_eps) > 1:
            raise RuntimeError("multipart series already spans episodes; refusing to move or split it")
        if old_eps and new_parts:
            ep = next(iter(old_eps))
            old_group_ids = [_item_id(it) for e, it in old_pairs if e == ep]
            current_ids = [_item_id(it) for it in current_items_by_ep[ep]]
            if current_ids[-len(old_group_ids):] != old_group_ids:
                raise RuntimeError(f"new multipart continuation for EP{ep} is not an end-append; refusing to reorder existing stories")
            category = current_categories[ep]
            target_s = (confessions_minutes if category == "confessions" else stories_minutes) * 60.0
            before = PK.est_seconds(current_items_by_ep[ep])
            after = PK.est_seconds(current_items_by_ep[ep] + new_parts)
            if before >= target_s or abs(target_s - after) >= abs(target_s - before):
                raise RuntimeError(f"multipart continuation for EP{ep} cannot be safely end-appended under the target-length rule")
            theme = current_themes[ep]
            if category == "submitted" and theme and theme != "submitted_stories":
                for part in new_parts:
                    part["video_type"] = theme
            for part in new_parts:
                key = _item_id(part)
                current_items_by_ep[ep].append(part)
                remaining.pop(key, None)
                appended.append({"episode": ep, "id": key, "source": part.get("url"),
                                 "before_seconds": round(before), "after_seconds": round(after),
                                 "target_seconds": round(target_s), "multipart": True})
    # Same-kind under-target episodes may receive one new story at the end only when
    # it strictly improves target distance; existing order is never changed.
    for ep in sorted(current_items_by_ep):
        category = current_categories[ep]
        theme = current_themes[ep]
        if category == "creepypasta":
            continue
        target_s = (confessions_minutes if category == "confessions" else stories_minutes) * 60.0
        while True:
            current_items = current_items_by_ep[ep]
            before = PK.est_seconds(current_items)
            if before >= target_s:
                break
            candidates = []
            for key, item in remaining.items():
                item_category = ("confessions" if key in {
                    _item_id(x) for x in pools.get("confessions_scraped", [])
                } else ("creepypasta" if item.get("source") == "creepypasta_fandom_wiki" or
                       item.get("video_type") == "creepypasta_fandom_wiki" else "submitted"))
                if item_category != category or key in series_ids:
                    continue
                if category == "submitted" and theme and theme != "submitted_stories" and item.get("video_type") != theme:
                    continue
                after = PK.est_seconds(current_items + [item])
                old_gap, new_gap = abs(target_s - before), abs(target_s - after)
                if new_gap < old_gap:
                    candidates.append((new_gap, key, item, before, after))
            if not candidates:
                break
            _, key, item, before, after = min(candidates, key=lambda row: (row[0], row[1]))
            current_items_by_ep[ep].append(item)
            remaining.pop(key)
            appended.append({"episode": ep, "id": key, "source": item.get("url"),
                             "before_seconds": round(before), "after_seconds": round(after),
                             "target_seconds": round(target_s)})

    new_story_items = [item for key, item in remaining.items() if item.get("source") != "creepypasta_fandom_wiki" and item.get("video_type") != "creepypasta_fandom_wiki"]
    fandom_items = [item for key, item in remaining.items() if item.get("source") == "creepypasta_fandom_wiki" or item.get("video_type") == "creepypasta_fandom_wiki"]
    new_conf_ids = {_item_id(it) for it in pools.get("confessions_scraped", [])}
    new_conf = [it for it in new_story_items if _item_id(it) in new_conf_ids]
    submitted = [it for it in new_story_items if _item_id(it) not in new_conf_ids]

    for item in submitted:
        if not item.get("video_type"):
            item["video_type"] = VT.classify(item, str(item.get("body") or ""))
    # Unify cross-theme multipart series before grouping, then keep each part run contiguous.
    for group in QO.series_groups(submitted):
        first_theme = group[0].get("video_type") or ""
        for item in group:
            if first_theme:
                item["video_type"] = first_theme
    submitted = qa._pool_series_adjacent(submitted)

    new_blocks: list[dict] = []
    for group in PK.pack(QO.order_episode_parts(new_conf), float(confessions_minutes) * 60.0):
        if group:
            new_blocks.append({"category": "confessions", "items": group,
                               "kind": "confessions_scraped", "existing": False})
    theme_groups: dict[str, list[dict]] = {}
    for item in submitted:
        theme_groups.setdefault(str(item.get("video_type") or "submitted_stories"), []).append(item)
    for theme, items in theme_groups.items():
        for group in PK.pack(QO.order_episode_parts(items), float(stories_minutes) * 60.0):
            if group:
                new_blocks.append({"category": "submitted", "items": group,
                                   "kind": theme, "existing": False})

    # Wiki/Fandom items are complete, independent stories; only linked multipart
    # groups are bundled. They are not mixed with Reddit submitted stories.
    if fandom_items:
        used = set()
        for group in QO.series_groups(fandom_items):
            ids = {_item_id(it) for it in group}
            used |= ids
            new_blocks.append({"category": "creepypasta", "items": group,
                               "kind": "creepypasta_fandom_wiki", "existing": False})
        for item in fandom_items:
            if _item_id(item) not in used:
                new_blocks.append({"category": "creepypasta", "items": [item],
                                   "kind": "creepypasta_fandom_wiki", "existing": False})

    movable = existing_blocks + new_blocks
    if not movable:
        raise RuntimeError("no movable episodes after validation")
    last_pinned_category = None
    if pinned:
        ep = max(pinned)
        last_pinned_category = _category(EQ.episode_type(ep, qa.QUEUE), EQ.episode_theme(ep, qa.QUEUE) or "", data.get(ep) or [])
    else:
        last_pinned_category = "submitted"
    cycle = ["creepypasta", "confessions", "submitted"]
    first_category = cycle[(cycle.index(last_pinned_category) + 1) % 3]
    ordered = _rr_blocks(movable, first_category)

    # Verify exact sequence preservation and explicitly permitted end-appends.
    append_map = defaultdict(list)
    for row in appended:
        append_map[row["episode"]].append(row["id"])
    removed_report = []
    for ep in sorted(free):
        before_ids = [_item_id(it) for it in data.get(ep, [])]
        allowed_removed = [sid for sid in before_ids if sid in deleted_ids and current_categories[ep] == "confessions"]
        removed_report.extend({"episode": ep, "id": sid} for sid in allowed_removed)
        survivors = [sid for sid in before_ids if sid not in set(allowed_removed)]
        after_ids = [_item_id(it) for it in current_items_by_ep[ep]]
        if after_ids != survivors + append_map[ep]:
            raise RuntimeError(f"EP{ep} story sequence changed beyond an allowed end-append/deletion")
        if PK.est_seconds(data.get(ep) or []) >= ((confessions_minutes if current_categories[ep] == "confessions" else stories_minutes) * 60.0) and append_map[ep]:
            raise RuntimeError(f"EP{ep} is at/over target but received an append")

    pinned_blocks = [blocks_by_number[e]["header"] + blocks_by_number[e].get("body", "").rstrip("\n")
                     for e in sorted(pinned)]
    output_blocks = list(pinned_blocks)
    planned = []
    number = start
    append_map = defaultdict(list)
    for row in appended:
        append_map[row["episode"]].append(row["id"])
    removed_by_ep = defaultdict(set)
    for row in removed_report:
        removed_by_ep[row["episode"]].add(row["id"])
    for block in ordered:
        kind = block["kind"]
        items = block["items"]
        minutes = confessions_minutes if block["category"] == "confessions" else stories_minutes
        old_number = block.get("old_number")
        if block.get("existing") and old_number is not None:
            old_header = blocks_by_number[old_number]["header"]
            new_header = re.sub(r"^## EP\d+\b", f"## EP{number}", old_header, count=1)
            changed = bool(append_map[old_number] or removed_by_ep[old_number])
            if changed:
                new_header = qa.header(number, qa._repack_label(kind, items, minutes, today), items)
                rendered = qa.render_block(new_header, items).rstrip("\n")
            else:
                rendered = new_header + blocks_by_number[old_number].get("body", "").rstrip("\n")
        else:
            label = qa._repack_label(kind, items, minutes, today)
            new_header = qa.header(number, label, items)
            rendered = qa.render_block(new_header, items).rstrip("\n")
        output_blocks.append(rendered)
        planned.append((number, block["category"], items, old_number))
        number += 1

    say(f"[safe-repack] preserved {len(existing_blocks)} existing movable episode blocks; "
        f"reordered whole blocks only")
    say(f"[safe-repack] created {len(new_blocks)} new episode blocks")
    say(f"[safe-repack] end-appended {len(appended)} stories; explicitly deleted confession tombstones {len(removed_report)}")
    if appended:
        for row in appended:
            say(f"  EP{row['episode']} + {row['id']}: {row['before_seconds']}s -> {row['after_seconds']}s (target {row['target_seconds']}s)")

    result = {"episodes": {ep: {"category": cat, "items": items, "old_number": old}
                           for ep, cat, items, old in planned},
              "pinned": sorted(pinned), "plan": planned, "backup": None,
              "appended": appended, "removed_deleted_confessions": removed_report,
              "content_audit": content_audit,
              "dropped": [{"author": i.get("author"), "title": i.get("title"), "url": i.get("url")} for i in dropped]}
    if not apply:
        say("\nSAFE DRY RUN ONLY - pass --apply to write")
        return result
    expected_by_ep = {ep: list(data.get(ep) or []) for ep in pinned}
    expected_by_ep.update({start + idx: block["items"] for idx, block in enumerate(ordered)})
    serialized = "\n".join([preamble.rstrip("\n")] + output_blocks).rstrip("\n") + "\n\n"
    import tempfile
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="drs-safe-repack-", suffix=".txt",
                                         dir=str(qa.QUEUE.parent), delete=False) as temp:
            temp.write(serialized.replace("\n", "\r\n").encode("utf-8"))
            temp_path = temp.name
        parsed = EQ.load(temp_path)
        if set(parsed) != set(expected_by_ep):
            raise RuntimeError("safe repack pre-write parser episode set mismatch")
        for ep, expected_items in expected_by_ep.items():
            if [_item_id(x) for x in parsed[ep]] != [_item_id(x) for x in expected_items]:
                raise RuntimeError(f"safe repack pre-write parser changed EP{ep} story order")
    finally:
        if temp_path:
            from pathlib import Path
            Path(temp_path).unlink(missing_ok=True)
    backup_tag = "repack_safe_" + datetime.datetime.now().strftime("%H%M%S")
    backup = qa.write_queue(preamble, output_blocks, backup_tag, backlog="",
                            content_gate_passed=True)
    result["backup"] = backup.name
    hold_path = qa.ROOT / "cache" / "alternation_hold.json"
    hold_tmp = hold_path.with_suffix(".json.tmp")
    hold_tmp.write_text("{}", encoding="utf-8")
    hold_tmp.replace(hold_path)
    pending_path = qa.ROOT / "cache" / "proof_pending_story_items.json"
    pending_tmp = pending_path.with_suffix(".json.tmp")
    pending_tmp.write_text(json_dumps({"built_unix": int(datetime.datetime.now().timestamp()),
                                      "items": proof_pending}), encoding="utf-8")
    pending_tmp.replace(pending_path)
    reparsed = EQ.load(qa.QUEUE)
    if set(reparsed) != set(expected_by_ep):
        raise RuntimeError("post-write parser episode count mismatch")
    for ep, expected_items in expected_by_ep.items():
        if [_item_id(it) for it in reparsed[ep]] != [_item_id(it) for it in expected_items]:
            raise RuntimeError(f"post-write parser story/order mismatch in EP{ep}")
    if unproven:
        audit_path = qa.ROOT / "cache" / "unproven_removed.json"
        prior = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path.exists() else {"entries": []}
        known = {str(x.get("post_id")) for x in prior.get("entries", [])}
        for item in unproven:
            match = _POST_ID.search(str(item.get("url") or ""))
            pid = match.group(1).lower() if match else ""
            if pid and pid not in known:
                prior.setdefault("entries", []).append({"post_id": pid, "author": item.get("author"),
                    "title": item.get("title"), "url": item.get("url"),
                    "reason": "No verified comment on a Joe-authored post linking to this author's own Reddit Story",
                    "status": "removed_no_author_history",
                    "removed_utc": int(datetime.datetime.now().timestamp())})
                known.add(pid)
        tmp = audit_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(prior, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(audit_path)
    result["written_episode_count"] = len(reparsed)
    return result


def json_dumps(value: Any) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, indent=2)

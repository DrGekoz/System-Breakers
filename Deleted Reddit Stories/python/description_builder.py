"""Canonical Deleted Reddit Stories YouTube description builder.

Every Deleted Reddit Stories upload uses this module so the description is
byte-identical whether it is produced by a fresh run, a resume, or a repair.
The layout is fixed and idempotent:

    1. episode body blurb
    2. SOURCE STORIES            (real Reddit post links, linked-real mode)
    3. CHAPTERS
    4. Tags:                     (description tag block, after the chapters)
    5. Check out our other channels:
    6. Want to join the revolution? ... Discord invite

`upload_tags()` returns the subset that fits YouTube's 500-character tags
field limit; the description tag block always carries the full bank.

Run standalone to (re)build the files for an episode:

    python python/description_builder.py --episode episodes/episode_005
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
SHARED = ROOT.parent  # F:/aaaaaVIBECODING/System Breakers
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))

from cross_channel_descriptions import (  # noqa: E402
    CHANNEL_REGISTRY,
    DESCRIPTION_LIMIT,
    TAGS_TITLE,
    other_channels_section,
    resolve_channel,
    tags_for_pipeline,
)

PIPELINE = "deleted-reddit-stories"
OWNER = resolve_channel(PIPELINE)

SUBMIT_STORY_BLOCK = (
    "HAVE A SCARY STORY OF YOUR OWN?\n\n"
    "Have a story to share? Submit it here:\n"
    "https://splitnode.com.au"
)

SECTION_TITLE = "Check out our other channels:"
SOURCE_TITLE = "SOURCE STORIES"
CHAPTERS_TITLE = "CHAPTERS"
DISCORD_LEAD = (
    "Want to join the revolution? Join our Discord community for early access "
    "to brand new videos before they drop publicly and vote on which systemic "
    "giants Split Node should tackle next! Click here:"
)
# The community invite used by the Split Node / Crayon Lore pipelines. Both
# the YSdqKR4wVB and RTjfPRHddB codes resolve to the same guild
# (1518844076886327357 "The Crayon Diet [YT Automated]").
DISCORD_INVITE = "https://discord.gg/RTjfPRHddB"

# YouTube's tags field rejects the whole upload with "invalid video keywords"
# once the combined tag text gets too long. Measured on this channel: 25 tags /
# 384 characters passed, 28 tags / 426 characters failed, so the real cap sits
# below the documented 500. 380 proven-safe characters.
UPLOAD_TAG_BUDGET = 380
UPLOAD_TAG_MAX_COUNT = 25

_HEADINGS = (SUBMIT_STORY_BLOCK.split("\n")[0], SECTION_TITLE, SOURCE_TITLE, CHAPTERS_TITLE, TAGS_TITLE)


def _lines(text: str) -> list[str]:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")


def strip_generated_sections(description: str) -> str:
    """Return only the episode body.

    Every generated section sits after the body in a fixed order, so the first
    generated heading marks the start of the tail and everything from there on
    is dropped. This makes a rebuild byte-identical on every re-run.
    """
    headings = {h.casefold() for h in _HEADINGS}
    discord_prefix = DISCORD_LEAD.casefold()[:40]
    out: list[str] = []
    for line in _lines(description):
        stripped = line.strip()
        lower = stripped.casefold()
        if lower in headings or lower.startswith(discord_prefix):
            break
        if lower.startswith(SECTION_TITLE.casefold()):
            break
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def strip_original_provenance_claims(description: str) -> str:
    text=str(description or "")
    text=re.sub(r"(?im)^.*(?:r/nosleep[- ]inspired|reddit stories|real reddit|subreddit stories|reddit horror|archive stories|deleted reddit).*$", "", text)
    text=re.sub(r"(?im)^.*r/nosleep label on the text cards.*$", "", text)
    return re.sub(r"\n{3,}","\n\n",text).strip()


def _chapter_timestamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    if total >= 3600:
        return f"{total // 3600}:{total % 3600 // 60:02d}:{total % 60:02d}"
    return f"{total // 60}:{total % 60:02d}"


def chapters_block(chapters) -> str:
    """Render chapter markers as YouTube requires (first must be 0:00)."""
    rows: list[str] = []
    if isinstance(chapters, dict):
        items=[chapters[k] for k in sorted(chapters,key=lambda x:str(x))]
    else:
        items=list(chapters or [])
    for item in items:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            seconds, label = item[0], item[1]
        elif isinstance(item, dict):
            seconds = item.get("time") or item.get("seconds") or 0
            label = item.get("title") or item.get("label") or ""
        else:
            continue
        label = re.sub(r"\s+", " ", str(label)).strip()
        if not label:
            continue
        rows.append(f"{_chapter_timestamp(float(seconds))} - {label}")
    if not rows:
        return ""
    if not rows[0].startswith("0:00"):
        rows.insert(0, "0:00 - Intro")
    return f"{CHAPTERS_TITLE}\n" + "\n".join(rows)


def sources_block(sources) -> str:
    """Render real Reddit post credits with their canonical URLs."""
    rows: list[str] = []
    if isinstance(sources, dict):
        items = [sources[k] for k in sorted(sources, key=lambda x: str(x))]
    else:
        items = list(sources or [])
    for index, item in enumerate(items, 1):
        if isinstance(item, str):
            url, title, author, subreddit = item, "", "", ""
        elif isinstance(item, dict):
            url = item.get("url") or item.get("source") or ""
            title = item.get("title") or ""
            author = item.get("author") or ""
            subreddit = item.get("subreddit") or ""
        else:
            continue
        url = str(url).strip()
        if not url:
            continue
        head = f"{index}. "
        if title:
            head += re.sub(r"\s+", " ", str(title)).strip()
        if author:
            head += f" — u/{str(author).lstrip('u/')}"
        if subreddit:
            head += f" (r/{str(subreddit).lstrip('r/')})"
        rows.append(f"{head}\n{url}")
    if not rows:
        return ""
    return f"{SOURCE_TITLE}\n" + "\n".join(rows)


def discord_block() -> str:
    return f"{DISCORD_LEAD} {DISCORD_INVITE}"


def upload_tags(tags, budget: int = UPLOAD_TAG_BUDGET,
                max_count: int = UPLOAD_TAG_MAX_COUNT) -> list[str]:
    """Trim the tag bank to what the YouTube tags field actually accepts."""
    selected: list[str] = []
    used = 0
    for tag in tags or []:
        if len(selected) >= max_count:
            break
        if used + len(tag) > budget:
            continue
        selected.append(tag)
        used += len(tag)
    return selected


def _original_story_tags(tags):
    banned=("reddit","nosleep","subreddit","creepypasta","true scary","real horror","deleted posts","archive stories")
    return [str(t) for t in (tags or []) if not any(w in str(t).casefold() for w in banned)]


def ep_is_original(body: str) -> bool:
    return "original story" in str(body).casefold() and "ads_doctor_melbourne" in str(body).casefold()


def build_description(
    body: str,
    *,
    sources=None,
    chapters=None,
    tags=None,
    context: str = "",
    limit: int = DESCRIPTION_LIMIT,
) -> str:
    """Compose the canonical description, trimmed to YouTube's limit."""
    body = strip_generated_sections(body)
    if ep_is_original(body): body=strip_original_provenance_claims(body)
    source_text = sources_block(sources)
    chapter_text = chapters_block(chapters)

    fixed_tail = "\n\n".join(
        part for part in (SUBMIT_STORY_BLOCK, other_channels_section(OWNER), discord_block()) if part
    )

    def compose(body_text: str, selected) -> str:
        parts = [p for p in (body_text, source_text, chapter_text) if p]
        if selected:
            parts.append(f"{TAGS_TITLE}\n{', '.join(selected)}")
        if fixed_tail:
            parts.append(fixed_tail)
        return "\n\n".join(parts).strip()

    context_text=f"{context}\n{body}"
    if ep_is_original(body):
        candidates=_original_story_tags(tags)
    else:
        candidates=tags_for_pipeline(PIPELINE,tags=tags,context=context_text)
    selected: list[str] = []
    for candidate in candidates[:100]:
        trial = selected + [candidate]
        if len(compose(body, trial)) <= limit:
            selected = trial
        else:
            break
    if not selected and candidates:
        selected = candidates[:1]
    result = compose(body, selected)
    if len(result) > limit:
        # Trim the body at a newline, keeping every fixed section intact.
        keep = min(50, len(candidates))
        selected = candidates[:keep]
        budget = max(0, limit - len(compose("", selected)) - 2)
        if budget > 0:
            cut = body[:budget]
            newline = cut.rfind("\n")
            if newline >= max(0, budget // 2):
                cut = cut[:newline]
            body = cut.rstrip()
        result = compose(body, selected)
    return result[:limit]


def discord_announcement(description: str) -> str:
    """Description minus every link section and the tag block.

    The chapter list is NOT a link section or a tag block, so it stays: Discord
    readers get the same episode blurb and the same timestamps as YouTube.
    """
    lines = _lines(description)
    body: list[str] = []
    chapters: list[str] = []
    mode = "body"
    for line in lines:
        stripped = line.strip()
        lower = stripped.casefold()
        if lower in {SOURCE_TITLE.casefold(), TAGS_TITLE.casefold(),
                     SECTION_TITLE.casefold()}:
            mode = "skip"
            continue
        if lower.startswith(DISCORD_LEAD.casefold()[:40]):
            mode = "skip"
            continue
        if lower == CHAPTERS_TITLE.casefold():
            mode = "chapters"
            continue
        if mode == "skip":
            continue
        (chapters if mode == "chapters" else body).append(line)
    body_text = re.sub(r"\n{3,}", "\n\n", "\n".join(body)).strip()
    chapter_text = re.sub(r"\n{3,}", "\n\n", "\n".join(chapters)).strip()
    parts = [body_text] if body_text else []
    if chapter_text:
        # Keep the heading: a bare list of timestamps reads as a formatting bug.
        parts.append(f"{CHAPTERS_TITLE}\n{chapter_text}")
    return "\n\n".join(parts).strip()


def count_description_tags(description: str) -> int:
    """Count the comma-separated tags in the visible Tags block."""
    lines = _lines(description)
    for index, line in enumerate(lines):
        if line.strip().casefold() != TAGS_TITLE.casefold():
            continue
        collected = ""
        for following in lines[index + 1:]:
            if following.strip():
                collected = following.strip()
                break
        if not collected:
            return 0
        return len([t for t in (x.strip() for x in collected.split(",")) if t])
    return 0


def chapters_from_manifest(episode: Path) -> list[list]:
    """Derive real chapter timestamps from the assembled render timeline."""
    manifest_path = episode / "render_manifest.json"
    if not manifest_path.exists():
        return []
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    timeline = manifest.get("timeline") or []
    titles: dict[int, str] = {}
    for item in timeline:
        if item.get("kind") != "story_title":
            continue
        story = int(item.get("story") or 0)
        label = str(item.get("chapter_label") or "").strip()
        if not label:
            tjson = episode / "titles.json"
            if tjson.exists():
                try:
                    pool = json.loads(tjson.read_text(encoding="utf-8")).get("titles", [])
                    if story - 1 < len(pool):
                        label = str(pool[story - 1]).strip()
                except Exception:
                    label = ""
        titles[story] = label or f"Story {story}"
    chapters: list[list] = []
    elapsed = 0.0
    for index, item in enumerate(timeline):
        if index == 0:
            chapters.append([0, "Intro"])
        kind = item.get("kind")
        if kind == "story_title":
            story = int(item.get("story") or 0)
            chapters.append([int(round(elapsed)), titles.get(story, f"Story {story}")])
        elapsed += float(item.get("duration") or 0)
    return chapters


def sources_from_story_json(episode: Path) -> list[dict]:
    """Authoritative per-post credits; synthetic originals never receive fake source links."""
    meta_path = episode / "description_meta.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("source_mode") == "original-drgekoz":
                return []
        except (OSError, ValueError):
            pass
    rows: list[dict] = []
    for f in sorted(episode.glob("story_*.json")):
        if "_comments" in f.name:
            continue
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        url = d.get("source_url") or d.get("url") or ""
        post_id = d.get("post_id") or ""
        if not url and post_id:
            sub = d.get("subreddit") or ""
            url = f"https://www.reddit.com/r/{sub}/comments/{post_id}"
        if not url:
            continue
        rows.append({
            "title": d.get("title") or "",
            "author": d.get("author") or "",
            "subreddit": d.get("subreddit") or "",
            "url": str(url).strip(),
        })
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the canonical episode description files")
    ap.add_argument("--episode", required=True)
    ap.add_argument("--title", default="")
    ap.add_argument("--body", default="")
    ap.add_argument("--write-doc", action="store_true")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    meta_path = ep / "description_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    if ep.name == "episode_061":
        meta_path=ep/"description_meta.json"
        meta=json.loads(meta_path.read_text(encoding="utf-8"))
        meta["title"]="The Reader's Den | Original Story by Split Node"
        meta["body"]="The Reader's Den is original fiction written for Split Node from source material supplied by Ads_Doctor_Melbourne. No Reddit post is claimed or linked.\n\nORIGINAL STORY\nThis story was written by Split Node from an original story supplied by Ads_Doctor_Melbourne. It is original fiction.\nCopyright © 2026 DrGekoz / Split Node. All rights reserved.\n\nSubscribe for more original horror from Split Node.\n#originalstory #horrorstories #splitnode"
        meta["sources"]=[];meta["synthetic_display_subreddit"]="";meta["synthetic_reddit_presentation"]=False;meta["tags"]=_original_story_tags(meta.get("tags"))
        (ep/"description_meta.json").write_text(json.dumps(meta,indent=2,ensure_ascii=False),encoding="utf-8")
    if args.title:
        meta["title"] = args.title
    if args.body:
        meta["body"] = args.body
    if not meta.get("chapters"):
        if meta.get("source_mode")=="original-drgekoz":
            chapters=[[0,"The Reader's Den"]]
        else:
            meta["chapters"] = chapters_from_manifest(ep)
    # FAIL CLOSED ON A MISSING CHAPTER BLOCK. An episode with no CHAPTERS section
    # loses its markers on YouTube ("Fix chapters" then has nothing to work with)
    # and, worse, the failure is invisible: the description still renders and the
    # upload still succeeds. The chapter list is derived from the ASSEMBLED
    # timeline, so before assembly there is genuinely nothing to derive and this
    # is only a warning. Once render_manifest.json exists, empty chapters mean
    # the derivation broke and the episode must not be published as-is.
    manifest_path = ep / "render_manifest.json"
    if manifest_path.exists() and meta.get("source_mode")!="original-drgekoz" and len(meta.get("chapters") or []) < 2:
        raise SystemExit(
            "description_builder: render_manifest.json exists but no CHAPTERS could be "
            f"derived from its timeline ({manifest_path}). Refusing to publish a "
            "description with no chapter markers.")
    if not manifest_path.exists():
        print("[DESCRIPTION] render_manifest.json not present yet - chapters will be "
              "derived once assembly has run (this is expected pre-assembly)")
    if meta.get("source_mode")=="original-drgekoz":
        meta["synthetic_display_subreddit"]=""
        meta["synthetic_reddit_presentation"]=False
        meta["tags"]=_original_story_tags(meta.get("tags"))
        meta["sources"]=[]
    derived_sources = sources_from_story_json(ep)
    if derived_sources:
        meta["sources"] = derived_sources
    elif meta.get("sources") is None and (ep / "sources.json").exists():
        meta["sources"] = json.loads((ep / "sources.json").read_text(encoding="utf-8"))
    description = build_description(
        meta.get("body", ""),
        sources=meta.get("sources"),
        chapters=meta.get("chapters"),
        tags=meta.get("tags"),
        context=str(meta.get("title") or ""),
    )
    meta["description"] = description
    meta["upload_tags"] = upload_tags(_original_story_tags(tags_for_pipeline(
        PIPELINE, tags=meta.get("tags"), context=str(meta.get("title") or "") + "\n" + description
    )) if meta.get("source_mode")=="original-drgekoz" else tags_for_pipeline(
        PIPELINE, tags=meta.get("tags"), context=str(meta.get("title") or "") + "\n" + description
    ))
    meta["discord_announcement"] = discord_announcement(description)
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    (ep / "description.txt").write_text(description, encoding="utf-8")
    (ep / "discord_announcement.txt").write_text(meta["discord_announcement"], encoding="utf-8")
    print(json.dumps({
        "episode": str(ep),
        "title": meta.get("title", ""),
        "description_chars": len(description),
        "description_tags": count_description_tags(description),
        "upload_tags": len(meta["upload_tags"]),
        "announcement_chars": len(meta["discord_announcement"]),
        "chapters": len(meta.get("chapters") or []),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

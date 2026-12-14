"""Shared curated cross-channel description sections and YouTube bulk updater.

The section is deterministic and idempotent. Pipeline names map to owning
YouTube destinations, so Split Node Shorts and Crayon Lore correctly use the
same owner as their parent channels.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

ROOT = Path(__file__).resolve().parent
HOME = Path.home()
REPORT_ROOT = ROOT / "cross_channel_reports"
SECTION_START = "<!-- OTHER_CHANNELS_START -->"
SECTION_END = "<!-- OTHER_CHANNELS_END -->"
SECTION_TITLE = "Check out our other channels:"
DESCRIPTION_LIMIT = 5000
DESCRIPTION_BYTE_LIMIT = 5000
TAGS_TITLE = "Tags:"
DSSC_DISCORD_INVITE = "https://discord.gg/RTjfPRHddB"
DSSC_DISCORD_LINE = (
    "Join the Crayon Diet Discord for community discussion and early episodes:\n"
    + DSSC_DISCORD_INVITE
)

# Ordered, channel-specific vocabularies. The formatter takes the first 100
# unique candidates after adding supplied/episode-specific tags. Keeping this
# data deterministic means an upload and a retro-edit produce identical text.
FULL_LENGTH_TAG_BANKS: dict[str, list[str]] = {
    "split-node": [
        "split node", "ai documentary", "cinematic documentary", "investigative documentary",
        "true story", "real world stories", "money hacks", "money hack", "money loopholes",
        "lottery loopholes", "lottery math", "beat the system", "hidden strategies",
        "financial hacks", "personal finance hacks", "legal loopholes", "consumer hacks",
        "cybersecurity stories", "hacker stories", "tech stories", "internet mysteries",
        "business investigation", "business stories", "entrepreneur stories", "startup stories",
        "technology documentary", "digital culture", "online scams", "fraud investigation",
        "case study", "how it works", "explained documentary", "deep dive documentary",
        "modern history", "news analysis", "current events", "real people real stories",
        "unexpected success", "financial freedom", "side hustle", "wealth strategy",
        "investing explained", "risk and reward", "systems thinking", "strategy explained",
        "documentary narration", "cinematic storytelling", "ai storytelling", "ai generated video",
        "long form documentary", "full length documentary", "dark documentary", "mystery documentary",
        "business loophole", "money making ideas", "wealth building", "smart money moves",
        "hidden opportunity", "unusual stories", "the system explained", "behind the story",
        "deep research", "documentary channel", "youtube documentary", "new technology",
        "digital investigation", "clever strategies", "how people make money", "odds and probability",
    ],
    "deleted-reddit-stories": [
        "deleted reddit stories", "reddit stories", "reddit reads", "real reddit stories", "reddit horror",
        "reddit horror stories", "scary reddit stories", "reddit scary stories", "reddit compilation",
        "best of reddit", "creepy reddit", "nosleep", "nosleep stories", "r nosleep",
        "creepypasta", "creepy pasta", "r creepypasta", "tales from the creeps", "dreading",
        "horror stories", "scary stories", "creepy stories", "true scary stories", "real horror",
        "true horror stories", "horror narration", "scary story narration", "narrated horror",
        "narrated stories", "story narration", "storytime horror", "horror compilation",
        "scary stories compilation", "long form horror", "full length horror", "horror audiobook",
        "audiobook horror", "dark stories", "disturbing stories", "unsettling stories",
        "terrifying stories", "frightening stories", "chilling stories", "bone chilling stories",
        "nightmare fuel", "sleep with the lights on", "do not watch alone", "late night horror",
        "bedtime horror", "midnight stories", "campfire stories", "horror community",
        "internet horror", "dark internet", "deleted posts", "archive stories", "forgotten stories",
        "subreddit stories", "reddit confessions", "dark confession", "confession stories",
        "anonymous stories", "urban legends", "cryptids", "entity stories", "shadow people",
        "ghost stories", "haunted stories", "haunted house stories", "paranormal stories",
        "supernatural horror", "possession stories", "demon stories", "monster stories",
        "psychological horror", "stalker stories", "home invasion stories", "asylum stories",
        "hospital horror", "forest horror", "road trip horror", "phone call horror",
        "voicemail horror", "missing person stories", "unsolved horror", "mystery horror",
        "cursed stories", "night shift stories", "small town horror", "folk horror",
        "horror shorts", "horror channel", "scary story channel", "deep web stories",
    ],
    "crayon-diet": [
        "the crayon diet", "crayon diet", "ai debate", "political debate show", "comedy debate",
        "comedy podcast", "ai podcast", "ai comedy", "current events comedy", "political comedy",
        "satirical debate", "news satire", "social commentary", "internet culture", "ai characters",
        "ai generated comedy", "funny ai", "comedy show", "debate show", "argument comedy",
        "absurd comedy", "unhinged comedy", "dark comedy", "character comedy", "animated comedy",
        "voice acted comedy", "comedy entertainment", "current affairs", "political satire",
        "news commentary", "culture commentary", "technology commentary", "hot takes", "wild opinions",
        "funny arguments", "chaotic debate", "comedy characters", "fictional debate", "ai entertainment",
        "long form comedy", "full length comedy", "comedy episode", "podcast episode", "youtube comedy",
        "duck pope", "broccolini biceps", "big tony mozarella", "bro-tech", "skibidi sarah",
        "ai storytelling", "character voices", "improv comedy", "satirical podcast", "funny podcast",
        "politics explained badly", "debate highlights", "comedy commentary", "viral comedy", "new episode",
        "pop culture debate", "big opinions", "ridiculous arguments", "comedic news", "entertainment show",
        "ai creators", "generative ai", "original characters", "animated podcast", "full episode",
    ],
    "crayon-lore": [
        "crayon lore", "the crayon diet", "ai story", "ai storytelling", "lore", "backstory",
        "character backstory", "fictional universe", "original characters", "animated story",
        "ai animation", "cinematic story", "character lore", "worldbuilding", "fictional history",
        "comedy lore", "comedy story", "surreal story", "absurd fiction", "character origin",
        "origin story", "the crayon diet lore", "duck pope lore", "broccolini biceps lore",
        "big tony lore", "bro-tech lore", "skibidi sarah lore", "ai generated story", "ai fiction",
        "voice acted story", "narrated story", "long form story", "full length story", "story episode",
        "youtube storytelling", "animated lore", "fictional documentary", "cinematic animation",
        "character driven story", "ensemble cast", "story universe", "hidden lore", "deep lore",
        "funny characters", "chaotic characters", "surreal comedy", "internet mythology", "digital folklore",
        "creative storytelling", "original fiction", "comedy fiction", "fantasy comedy", "narrative video",
        "episode story", "lore explained", "storytime", "fictional world", "ai creative project",
        "character voices", "immersive story", "visual storytelling", "audio storytelling", "animated podcast",
        "full episode", "new lore", "backstory explained", "the lore continues", "cinematic narration",
    ],
    "consciousness-protocol": [
        "consciousness protocol", "sleep meditation", "guided sleep", "asmr whisper", "whisper meditation",
        "deep sleep", "guided hypnosis", "sleep hypnosis", "meditation", "subconscious reprogramming",
        "sleep affirmations", "fall asleep fast", "relaxation music", "calming meditation", "bedtime meditation",
        "night meditation", "deep relaxation", "mindfulness meditation", "visualization meditation",
        "guided visualization", "sleep aid", "insomnia relief", "stress relief", "anxiety relaxation",
        "calm mind", "peaceful sleep", "healing sleep", "sleep programming", "overnight meditation",
        "long sleep meditation", "full length meditation", "2 hour meditation", "3 hour meditation",
        "whispered affirmations", "positive affirmations", "wealth affirmations", "abundance meditation",
        "manifestation meditation", "subconscious mind", "inner peace", "self improvement meditation",
        "relaxing ambient music", "ambient sleep music", "binaural beats", "isochronic tones",
        "frequency meditation", "432 hz meditation", "528 hz meditation", "sleep soundscape",
        "calm background music", "guided relaxation", "deep healing meditation", "body scan meditation",
        "breathing meditation", "mind reset", "mental transformation", "overnight affirmations",
        "sleep journey", "soothing voice", "quiet meditation", "restful sleep", "sleep routine",
        "meditation for sleep", "relaxation for sleep", "hypnotic relaxation", "calming voice",
        "dream state", "night time relaxation", "peaceful night", "mindfulness sleep", "long form meditation",
    ],
    "deep-space-social-club": [
        "deep space social club", "deep space", "electronic music", "electronic music mix", "dj mix",
        "continuous mix", "full length music", "long form music", "club music", "late night music",
        "night drive music", "night drive", "night drive synthwave", "synthwave", "synth wave",
        "retro synthwave", "80s synthwave", "90s synthwave", "deep progressive synthwave",
        "progressive synthwave", "deep synthwave", "retrowave", "retro wave", "vaporwave",
        "chillwave", "future retro", "retro futurism", "80s music", "1980s music", "90s music",
        "1990s music", "retro music", "retro electronic music", "vintage synthesizers", "analog synths",
        "synthesizer music", "drum machine", "electronic beats", "instrumental electronic music",
        "progressive house", "deep house", "psychedelic house", "psyhouse", "space house",
        "cosmic disco", "nu disco", "synth funk", "ambient house", "acid house", "acid techno",
        "melodic techno", "hypnotic techno", "progressive techno", "trance music", "deep trance",
        "breakbeat", "downtempo electronic", "cosmic music", "space music", "nightclub mix",
        "after hours music", "late night drive", "music for driving", "music for night driving",
        "chill electronic music", "atmospheric electronic", "hypnotic electronic", "moody electronic",
        "cinematic electronic", "retro gaming music", "ps2 aesthetic", "retro ps2", "low poly aesthetic",
        "crt aesthetic", "vhs aesthetic", "neon night", "cosmic night drive", "interstellar vibes",
        "sci fi music", "futuristic music", "underground electronic", "deep listening", "audiophile mix",
        "retro club music", "80s electronic", "90s electronic", "retro dance music", "electronic set",
        "music mix 2026", "original electronic music", "ai music", "produced mixed mastered",
    ],
    "gekz-radio": [
        "gekz radio", "tech news", "technology news", "daily tech news", "tech news today",
        "technology", "tech", "ai news", "artificial intelligence news", "ai", "chatgpt",
        "openai", "google", "microsoft", "apple", "nvidia", "meta", "amazon", "tesla",
        "spacex", "semiconductors", "chips", "gpu", "software", "hardware", "startups",
        "startup news", "big tech", "silicon valley", "cybersecurity", "data breach",
        "privacy", "hacking", "crypto", "cryptocurrency", "bitcoin", "electric vehicles",
        "robotics", "quantum computing", "science news", "research", "innovation",
        "social media", "tech industry", "tech business", "earnings", "acquisitions",
        "regulation", "antitrust", "tech podcast", "tech briefing", "news briefing",
        "morning tech news", "tech roundup", "tech recap", "gadgets", "consumer tech",
        "smartphones", "laptops", "apps", "developer news", "open source", "cloud computing",
        "machine learning", "large language models", "llm", "generative ai", "automation",
        "future tech", "emerging tech", "tech explained", "tech analysis", "tech commentary",
        "daily briefing", "news podcast", "tech update", "what happened in tech",
        "tech stories", "technology explained", "tech deep dive", "ai explained",
    ],
}

# Context groups are inserted before the broad bank so title-derived genre and
# mood terms remain high priority when the 5,000-character limit trims tags.
CONTEXT_TAG_GROUPS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("night drive", "night-drive"), ("night drive music", "night drive synthwave", "late night drive", "midnight drive", "driving music", "night cruising")),
    (("synthwave", "synth wave", "retrowave", "retro wave"), ("synthwave music", "retro synthwave", "deep synthwave", "progressive synthwave", "night drive synthwave", "80s synthwave", "90s synthwave", "analog synthwave", "neon synthwave")),
    (("80s", "1980", "eighties"), ("80s music", "1980s music", "80s electronic", "80s synth music", "eighties music", "retro 80s music")),
    (("90s", "1990", "nineties"), ("90s music", "1990s music", "90s electronic", "90s hip hop", "nineties music", "retro 90s music")),
    (("jazz-hop", "jazz hop", "jazz"), ("jazz hop", "jazz-hop music", "jazz rap", "lofi jazz", "jazz beats", "jazzy hip hop", "boom bap jazz")),
    (("hip hop", "hip-hop", "boombap", "boom bap"), ("hip hop music", "lofi hip hop", "boom bap", "instrumental hip hop", "chill hop", "jazz rap")),
    (("progressive house", "progressive"), ("progressive house music", "deep progressive", "melodic progressive", "progressive electronic", "progressive club music")),
    (("deep house",), ("deep house music", "deep house mix", "chill house", "late night house", "underground house")),
    (("psy", "psychedelic", "psytrance"), ("psychedelic music", "psychedelic house", "psyhouse", "progressive psytrance", "cosmic psytrance")),
    (("ambient", "soundscape"), ("ambient music", "ambient electronic", "atmospheric music", "dreamy soundscape", "deep listening music")),
    (("sleep", "meditation", "hypnosis"), ("sleep music", "sleep meditation", "guided relaxation", "deep sleep music", "bedtime meditation", "whisper meditation")),
    (("affirmation", "abundance", "manifestation"), ("affirmations for sleep", "abundance affirmations", "manifestation meditation", "positive affirmations", "subconscious programming")),
    (("brain hack", "terminal prompt", "quantum code", "rogue ai"), ("brain hack meditation", "ai meditation", "subconscious programming", "terminal meditation", "cyber meditation")),
    (("lottery", "money hack", "money hacks", "loophole", "beat the system"), ("lottery strategy", "money making ideas", "financial loophole", "legal money hack", "systems thinking")),
    (("lore", "backstory", "origin story"), ("character lore", "origin story", "fictional universe", "worldbuilding", "backstory explained")),
    (("story", "documentary", "investigation"), ("cinematic storytelling", "narrated story", "documentary storytelling", "deep dive", "true story documentary")),
    (("debate", "politic", "current events"), ("political satire", "comedy debate", "news commentary", "current events comedy", "social commentary")),
)

# These are public channel IDs verified through YouTube Data API v3.
# `editable` is deliberately false for DSSC until its own OAuth file exists.
CHANNEL_REGISTRY = OrderedDict([
    ("split-node", {
        "name": "Split Node",
        "channel_id": "UCDDfP6EniEaIb3vJRRaUIEg",
        "url": "https://www.youtube.com/channel/UCDDfP6EniEaIb3vJRRaUIEg",
        "credentials": HOME / ".youtube-upload-credentials.json",
        "editable": True,
    }),
    ("crayon-diet", {
        "name": "The Crayon Diet",
        "channel_id": "UCjGjThM4mIAJpbqDts3PzBg",
        "url": "https://www.youtube.com/channel/UCjGjThM4mIAJpbqDts3PzBg",
        "credentials": HOME / ".youtube-upload-credentials.json.crayondiet.bak",
        "editable": True,
    }),
    ("consciousness-protocol", {
        "name": "Consciousness Protocol",
        "channel_id": "UCiFuFDmFYl1zVqiMMAQFn_w",
        "url": "https://www.youtube.com/channel/UCiFuFDmFYl1zVqiMMAQFn_w",
        "credentials": HOME / ".youtube-upload-credentials-cp.json",
        "editable": True,
    }),
    ("deep-space-social-club", {
        "name": "Deep Space Social Club",
        "channel_id": "UCyoCinlmSxBPkMBlN-4udMQ",
        "url": "https://www.youtube.com/channel/UCyoCinlmSxBPkMBlN-4udMQ",
        "credentials": HOME / ".youtube-upload-credentials.json.dssc",
        "editable": False,
    }),
    ("drgekoz", {
        "name": "DrGekoz",
        "channel_id": "UCttvR9fM-xSqfDTVJ_sBEpg",
        "url": "https://www.youtube.com/@DrGekoz",
        "credentials": HOME / ".youtube-upload-credentials-gekz.json",
        "editable": True,
    }),
])

PIPELINE_OWNERS = {
    "split-node": "split-node",
    "split-node-shorts": "split-node",
    "deleted-reddit-stories": "split-node",
    "crayon-diet": "crayon-diet",
    "crayon-lore": "crayon-diet",
    "consciousness-protocol": "consciousness-protocol",
    "deep-space-social-club": "deep-space-social-club",
    "gekz-radio": "drgekoz",
    "drgekoz": "drgekoz",
}


def resolve_channel(value: str | None) -> str:
    """Resolve a key, pipeline key, channel ID, or display name to a key."""
    raw = str(value or "").strip().casefold()
    if raw in PIPELINE_OWNERS:
        return PIPELINE_OWNERS[raw]
    for key, cfg in CHANNEL_REGISTRY.items():
        if raw in {key.casefold(), cfg["name"].casefold(), cfg["channel_id"].casefold()}:
            return key
    raise ValueError(f"unknown channel or pipeline: {value}")


def channel_registry() -> dict[str, dict[str, Any]]:
    """Return JSON-safe registry data without credential material."""
    return {
        key: {k: (str(v) if isinstance(v, Path) else v)
              for k, v in cfg.items() if k != "credentials"}
        for key, cfg in CHANNEL_REGISTRY.items()
    }


def _remove_marked_section(description: str) -> str:
    text = str(description or "").replace("\r\n", "\n").replace("\r", "\n")
    marked = re.compile(
        r"\n?\s*" + re.escape(SECTION_START) + r".*?" +
        re.escape(SECTION_END) + r"\s*\n?",
        re.IGNORECASE | re.DOTALL,
    )
    text = marked.sub("\n", text)
    # Remove an older unmarked version only when it consists of the heading
    # followed by bullet lines. Unrelated prose after it is preserved.
    legacy = re.compile(
        r"\n?\s*" + re.escape(SECTION_TITLE) +
        r"\s*\n(?:(?:[-*]\s+).*(?:\n|$))+",
        re.IGNORECASE,
    )
    text = legacy.sub("\n", text)
    return text.strip()


def other_channels_section(current: str) -> str:
    current_key = resolve_channel(current)
    lines = [SECTION_TITLE]
    for key, cfg in CHANNEL_REGISTRY.items():
        if key == current_key:
            continue
        lines.append(f"- {cfg['name']}: {cfg['url']}")
    return "\n".join(lines)


def with_other_channels(description: str, current: str) -> str:
    """Replace any prior cross-channel block and append exactly one current block."""
    base = _remove_marked_section(description)
    section = other_channels_section(current)
    return f"{base}\n\n{section}" if base else section


def _tag_pipeline_key(pipeline: str) -> str:
    raw = str(pipeline or "").strip().casefold()
    if raw in FULL_LENGTH_TAG_BANKS:
        return raw
    return raw if raw in PIPELINE_OWNERS else resolve_channel(raw)


def _clean_tag(value: Any) -> str:
    tag = re.sub(r"\s+", " ", str(value or "")).strip(" \t#")
    tag = tag.replace(",", " ")
    tag = re.sub(r"\s+", " ", tag).strip()
    if len(tag) < 2 or len(tag) > 80 or "\n" in tag or "\r" in tag:
        return ""
    return tag


def _iter_tags(values: Any):
    if values is None:
        return
    if isinstance(values, str):
        values = re.split(r"[,\n]", values)
    elif not isinstance(values, (list, tuple, set)):
        values = [values]
    for value in values:
        tag = _clean_tag(value)
        if tag:
            yield tag


def tags_for_pipeline(pipeline: str, tags: Any = None, context: str = "") -> list[str]:
    """Return up to 100 deterministic, context-aware full-length tags."""
    key = _tag_pipeline_key(pipeline)
    text = f"{context} {tags or ''}".casefold()
    candidates: list[str] = []
    candidates.extend(_iter_tags(tags) or [])
    # Deleted Reddit Stories is a horror narration channel: the generic context
    # groups are tuned for the documentary channels and pulling them in led the
    # tag block with "money loopholes"/"lottery math" style terms. That channel
    # uses its own bank alone, with any supplied/topic tags kept in front.
    if key != "deleted-reddit-stories":
        for needles, group in CONTEXT_TAG_GROUPS:
            if any(needle in text for needle in needles):
                candidates.extend(group)
    candidates.extend(FULL_LENGTH_TAG_BANKS.get(key, FULL_LENGTH_TAG_BANKS["split-node"]))
    # The final fallback keeps an unknown full-length caller useful without
    # silently producing a tagless description.
    if len(candidates) < 50:
        candidates.extend(FULL_LENGTH_TAG_BANKS["deep-space-social-club"])
    seen: set[str] = set()
    result: list[str] = []
    for candidate in candidates:
        tag = _clean_tag(candidate)
        marker = tag.casefold()
        if tag and marker not in seen:
            seen.add(marker)
            result.append(tag)
        if len(result) >= 100:
            break
    return result


def _remove_tags_section(description: str) -> str:
    """Remove canonical and legacy tag sections before rebuilding one."""
    lines = str(description or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    skipping = False
    stop_titles = {
        SECTION_TITLE.casefold(),
        "chapters:",
        "join the crayon diet discord for community discussion and early episodes:",
        "join the crayon diet discord for early episodes and community discussion:",
    }
    for line in lines:
        stripped = line.strip()
        lower = stripped.casefold()
        if not skipping and lower == TAGS_TITLE.casefold():
            skipping = True
            continue
        if not skipping and re.match(r"^tags:\s+", stripped, re.IGNORECASE):
            # Legacy pipelines used a one-line `Tags: a, b, c` suffix.
            continue
        if skipping:
            if lower in stop_titles or lower.startswith(SECTION_TITLE.casefold()):
                skipping = False
                out.append(line)
            continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def extract_description_tags(description: str) -> list[str]:
    """Extract the visible comma-separated Tags section for validation/tests."""
    lines = str(description or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for index, line in enumerate(lines):
        if line.strip().casefold() != TAGS_TITLE.casefold():
            continue
        values: list[str] = []
        for following in lines[index + 1:]:
            lower = following.strip().casefold()
            if lower in {SECTION_TITLE.casefold(), "chapters:"} or lower.startswith("join the crayon diet discord"):
                break
            values.extend(_iter_tags(following) or [])
        return values
    return []


def _trim_body_to_limit(body: str, budget: int) -> str:
    if budget <= 0:
        return ""
    if len(body) <= budget:
        return body
    cut = body[:budget]
    newline = cut.rfind("\n")
    if newline >= max(0, budget // 2):
        cut = cut[:newline]
    return cut.rstrip()


def full_length_description_for_pipeline(
    description: str,
    pipeline: str,
    tags: Any = None,
    context: str = "",
    limit: int = DESCRIPTION_LIMIT,
) -> str:
    """Build one idempotent, YouTube-safe description for a full-length video.

    Supplied/topic tags are highest priority, followed by context matches and
    the channel bank. If the complete body cannot hold 100 tags, tags are
    trimmed deterministically. If even 50 tags cannot fit, the body is trimmed
    at a newline so the required full-length tag block remains present and the
    API limit is never exceeded.
    """
    owner = PIPELINE_OWNERS.get(str(pipeline).strip().casefold(), str(pipeline))
    owner = resolve_channel(owner)
    body = _remove_tags_section(_remove_marked_section(description))
    context_text = f"{context}\n{body}"
    candidates = tags_for_pipeline(pipeline, tags=tags, context=context_text)

    def compose(body_text: str, selected: list[str]) -> str:
        parts = [body_text] if body_text else []
        if owner == "deep-space-social-club" and DSSC_DISCORD_INVITE not in body_text:
            parts.append(DSSC_DISCORD_LINE)
        parts.append(f"{TAGS_TITLE}\n{', '.join(selected)}")
        parts.append(other_channels_section(owner))
        return "\n\n".join(parts).strip()

    # Preserve the complete description whenever possible, preferring the
    # highest-priority candidates and never exceeding YouTube's limit.
    selected: list[str] = []
    for candidate in candidates[:100]:
        trial = selected + [candidate]
        if len(compose(body, trial)) <= limit:
            selected = trial
        else:
            break
    if len(selected) < min(50, len(candidates)):
        preferred = candidates[:min(50, len(candidates))]
        if len(compose(body, preferred)) > limit:
            selected = preferred
            fixed = compose("", selected)
            body_budget = max(0, limit - len(fixed) - 2)
            body = _trim_body_to_limit(body, body_budget)
        else:
            selected = preferred
    if not selected:
        # Keep the result valid even for an unusually large/hostile body.
        fixed = compose("", [candidates[0]] if candidates else ["full length video"])
        body = _trim_body_to_limit(body, max(0, limit - len(fixed) - 2))
        selected = [candidates[0]] if candidates else ["full length video"]
    result = compose(body, selected)
    if len(result) > limit:
        # This only handles an explicitly tiny custom limit used by tests or
        # callers. The normal YouTube limit has enough room for the 50-tag
        # minimum after the body trim above.
        selected = selected[:1]
        fixed = compose("", selected)
        body = _trim_body_to_limit(body, max(0, limit - len(fixed) - 2))
        result = compose(body, selected)
    return result[:limit]


def validate_full_length_description(description: str, current: str) -> dict[str, Any]:
    text = str(description or "")
    tags = extract_description_tags(text)
    base = validate_description(text, current)
    key = resolve_channel(current)
    discord_ok = key != "deep-space-social-club" or text.count(DSSC_DISCORD_INVITE) == 1
    result = dict(base)
    result.update({
        "description_under_limit": len(text) <= DESCRIPTION_LIMIT,
        "tags_section_present": text.count(TAGS_TITLE) == 1,
        "tag_count": len(tags),
        "tag_count_50_to_100": 50 <= len(tags) <= 100,
        "dssc_discord_present_once": discord_ok,
    })
    result["ok"] = bool(
        base.get("ok") and result["description_under_limit"] and
        result["tags_section_present"] and result["tag_count_50_to_100"] and discord_ok
    )
    return result


def is_short_video(video: dict[str, Any]) -> bool:
    """Identify Shorts without excluding short-duration full-length episodes."""
    snippet = video.get("snippet") or video
    title = str(snippet.get("title") or "")
    description = str(snippet.get("description") or "")
    text = f"{title}\n{description}"
    if re.search(r"(?i)(?:#shorts?\b|#ytshorts\b)", text):
        return True
    return bool(re.search(r"(?i)(?:^|[\s|_:#-])shorts?(?:$|[\s|_:#-]|\d)", title))


def description_for_pipeline(
    description: str,
    pipeline: str,
    *,
    full_length: bool = False,
    tags: Any = None,
    context: str = "",
) -> str:
    if full_length:
        return full_length_description_for_pipeline(description, pipeline, tags=tags, context=context)
    return with_other_channels(description, PIPELINE_OWNERS.get(pipeline, pipeline))


def validate_description(description: str, current: str) -> dict[str, Any]:
    text = str(description or "")
    current_key = resolve_channel(current)
    urls = [cfg["url"] for key, cfg in CHANNEL_REGISTRY.items() if key != current_key]
    section = text[text.rfind(SECTION_TITLE):] if SECTION_TITLE in text else ""
    return {
        "exactly_one_section": text.count(SECTION_TITLE) == 1,
        "heading_present": text.count(SECTION_TITLE) == 1,
        "current_excluded": CHANNEL_REGISTRY[current_key]["url"] not in section,
        "other_channels_present": all(url in section for url in urls),
        "ok": (
            text.count(SECTION_TITLE) == 1 and
            CHANNEL_REGISTRY[current_key]["url"] not in section and
            all(url in section for url in urls)
        ),
    }


class YouTubeClient:
    def __init__(self, channel_key: str, run_dir: Path):
        if requests is None:
            raise RuntimeError("requests is required for YouTube updates")
        self.channel_key = resolve_channel(channel_key)
        self.cfg = CHANNEL_REGISTRY[self.channel_key]
        self.cred_path = Path(self.cfg["credentials"])
        self.run_dir = run_dir
        self.token = ""
        self.data: dict[str, Any] = {}
        self.refreshes = 0
        self._load()

    def _load(self) -> None:
        if not self.cred_path.is_file():
            raise FileNotFoundError(f"credentials_missing:{self.cred_path}")
        self.data = json.loads(self.cred_path.read_text(encoding="utf-8"))
        self.token = str(self.data.get("access_token") or self.data.get("token") or "")
        if not self.token:
            raise RuntimeError("access_token_missing")

    def _save_token(self, token: str) -> None:
        self.data["access_token"] = token
        self.data["token"] = token
        self.cred_path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        self.token = token
        self.refreshes += 1

    def refresh(self) -> bool:
        if not self.data.get("refresh_token"):
            return False
        r = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": self.data.get("client_id"),
                "client_secret": self.data.get("client_secret"),
                "refresh_token": self.data.get("refresh_token"),
                "grant_type": "refresh_token",
            }, timeout=30,
        )
        if r.status_code != 200:
            return False
        token = r.json().get("access_token")
        if not token:
            return False
        self._save_token(token)
        return True

    def request(self, method: str, url: str, **kwargs):
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Authorization"] = f"Bearer {self.token}"
        kwargs["headers"] = headers
        kwargs.setdefault("timeout", 30)
        for attempt in range(4):
            r = requests.request(method, url, **kwargs)
            if r.status_code == 401 and attempt == 0 and self.refresh():
                headers["Authorization"] = f"Bearer {self.token}"
                continue
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            return r
        return r

    def verify_owner(self) -> dict[str, Any]:
        r = self.request(
            "GET", "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "snippet,contentDetails", "mine": "true"},
        )
        if r.status_code != 200:
            raise RuntimeError(f"channel_verify_http_{r.status_code}")
        items = r.json().get("items") or []
        if not items:
            raise RuntimeError("channel_not_found")
        item = items[0]
        actual_id = item.get("id")
        actual_name = item.get("snippet", {}).get("title", "")
        if actual_id != self.cfg["channel_id"] or actual_name != self.cfg["name"]:
            raise RuntimeError(
                f"wrong_channel:expected={self.cfg['name']}:{self.cfg['channel_id']}:"
                f"actual={actual_name}:{actual_id}"
            )
        return {
            "channel_id": actual_id,
            "channel_name": actual_name,
            "uploads_playlist": item.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads"),
        }

    def enumerate_videos(self, owner: dict[str, Any], batch_file: Path) -> list[dict[str, Any]]:
        playlist = owner.get("uploads_playlist")
        if not playlist:
            return []
        ids: list[str] = []
        page_token = None
        page = 0
        while True:
            params = {"part": "contentDetails,snippet", "playlistId": playlist, "maxResults": 50}
            if page_token:
                params["pageToken"] = page_token
            r = self.request("GET", "https://www.googleapis.com/youtube/v3/playlistItems", params=params)
            if r.status_code != 200:
                raise RuntimeError(f"playlist_items_http_{r.status_code}")
            obj = r.json()
            batch_ids = [x.get("contentDetails", {}).get("videoId") for x in obj.get("items", [])]
            batch_ids = [x for x in batch_ids if x]
            ids.extend(batch_ids)
            page += 1
            _append_jsonl(batch_file, {
                "kind": "playlist_batch", "channel": self.channel_key,
                "page": page, "count": len(batch_ids), "video_ids": batch_ids,
            })
            page_token = obj.get("nextPageToken")
            if not page_token:
                break

        videos: list[dict[str, Any]] = []
        for start in range(0, len(ids), 50):
            batch = ids[start:start + 50]
            r = self.request(
                "GET", "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "snippet,status,contentDetails", "id": ",".join(batch)},
            )
            if r.status_code != 200:
                raise RuntimeError(f"videos_list_http_{r.status_code}")
            rows = r.json().get("items", [])
            videos.extend(rows)
            _append_jsonl(batch_file, {
                "kind": "video_batch", "channel": self.channel_key,
                "offset": start, "count": len(rows),
                "video_ids": [x.get("id") for x in rows],
            })
        return videos

    def update_video(self, video: dict[str, Any], new_description: str) -> dict[str, Any]:
        snippet = dict(video.get("snippet") or {})
        body_snippet = {
            "title": snippet.get("title", ""),
            "description": new_description,
            "categoryId": snippet.get("categoryId", "22"),
        }
        for key in ("tags", "defaultLanguage", "defaultAudioLanguage"):
            if key in snippet:
                body_snippet[key] = snippet[key]
        r = self.request(
            "PUT", "https://www.googleapis.com/youtube/v3/videos",
            params={"part": "snippet"}, json={"id": video.get("id"), "snippet": body_snippet},
        )
        if r.status_code != 200:
            return {"ok": False, "http": r.status_code, "error": r.text[:500]}
        return {"ok": True, "http": r.status_code, "id": video.get("id")}


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def run_bulk(apply: bool = False, only: list[str] | None = None) -> dict[str, Any]:
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    run_dir = REPORT_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    requested = [resolve_channel(x) for x in only] if only else list(CHANNEL_REGISTRY)
    report: dict[str, Any] = {
        "run_id": run_id,
        "mode": "apply" if apply else "dry-run",
        "registry": channel_registry(),
        "channels": {},
    }
    for key in requested:
        cfg = CHANNEL_REGISTRY[key]
        result: dict[str, Any] = {
            "name": cfg["name"], "channel_id": cfg["channel_id"],
            "editable": bool(cfg["editable"]), "videos": [], "updated": 0,
            "unchanged": 0, "shorts_skipped": 0, "failures": [],
        }
        if not cfg["editable"]:
            result["status"] = "not_editable_no_oauth"
            result["credentials"] = str(cfg["credentials"])
            report["channels"][key] = result
            continue
        batch_file = run_dir / f"{key}_batches.jsonl"
        try:
            client = YouTubeClient(key, run_dir)
            owner = client.verify_owner()
            result["owner"] = owner
            videos = client.enumerate_videos(owner, batch_file)
            result["total_videos"] = len(videos)
            for video in videos:
                snippet = video.get("snippet") or {}
                title = str(snippet.get("title") or "")
                if is_short_video(video):
                    result["shorts_skipped"] += 1
                    row = {
                        "video_id": video.get("id"), "title": title, "channel": key,
                        "short": True, "changed": False,
                        "update": {"ok": True, "status": "short_skipped"},
                    }
                    result["videos"].append(row)
                    _append_jsonl(run_dir / "updates.jsonl", row)
                    continue
                old = str(snippet.get("description") or "")
                pipeline = key
                if key == "crayon-diet" and re.search(r"\bcrayon\s+lore\b", title, re.IGNORECASE):
                    pipeline = "crayon-lore"
                new = full_length_description_for_pipeline(
                    old, pipeline, tags=snippet.get("tags"), context=title
                )
                row = {
                    "video_id": video.get("id"),
                    "title": title,
                    "channel": key,
                    "pipeline": pipeline,
                    "short": False,
                    "old_length": len(old), "new_length": len(new),
                    "tag_count": len(extract_description_tags(new)),
                    "changed": old != new,
                    "validation": validate_full_length_description(new, key),
                }
                if old == new:
                    result["unchanged"] += 1
                    row["update"] = {"ok": True, "status": "unchanged"}
                elif apply:
                    row["update"] = client.update_video(video, new)
                    if row["update"].get("ok"):
                        result["updated"] += 1
                    else:
                        result["failures"].append({"video_id": video.get("id"), "error": row["update"]})
                else:
                    result["pending"] = int(result.get("pending", 0)) + 1
                result["videos"].append(row)
                _append_jsonl(run_dir / "updates.jsonl", row)
            result["status"] = "complete" if not result["failures"] else "partial_failure"
            result["token_refreshes"] = client.refreshes
        except Exception as exc:
            result["status"] = "failed"
            result["failures"].append({"error": type(exc).__name__, "message": str(exc)})
        report["channels"][key] = result
        (run_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    report["summary"] = {
        "editable_channels": sum(1 for x in report["channels"].values() if x.get("editable")),
        "videos_seen": sum(int(x.get("total_videos", 0)) for x in report["channels"].values()),
        "updated": sum(int(x.get("updated", 0)) for x in report["channels"].values()),
        "pending": sum(int(x.get("pending", 0)) for x in report["channels"].values()),
        "unchanged": sum(int(x.get("unchanged", 0)) for x in report["channels"].values()),
        "shorts_skipped": sum(int(x.get("shorts_skipped", 0)) for x in report["channels"].values()),
        "failures": sum(len(x.get("failures", [])) for x in report["channels"].values()),
    }
    (run_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Curated YouTube cross-channel description updater")
    ap.add_argument("--apply", action="store_true", help="perform YouTube videos.update calls")
    ap.add_argument("--channel", action="append", help="channel/pipeline key; repeatable")
    args = ap.parse_args(argv)
    report = run_bulk(apply=args.apply, only=args.channel)
    print(json.dumps({"run_id": report["run_id"], "mode": report["mode"], "summary": report["summary"], "channels": {
        k: {x: v.get(x) for x in ("name", "status", "total_videos", "pending", "updated", "unchanged", "shorts_skipped", "failures")}
        for k, v in report["channels"].items()
    }}, indent=2, ensure_ascii=False))
    return 0 if not report["summary"]["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

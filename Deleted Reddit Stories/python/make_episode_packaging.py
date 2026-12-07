"""Generate the episode packaging every Deleted Reddit Stories episode needs.

Produces, for one episode directory:

- ``titles.json``          the story titles in order, exactly as they appear on
                           the source posts (linked-real) or as authored
                           (custom/original)
- ``transition_summaries.json``
                           one summary per story, handed to the transition
                           writer
- ``narrative_config.json``
                           warning, intro, outro and the transition texts

Every text stays packaging-only: the warning is unique to the episode and never
reveals the ending, the linked-real intro states the stories were taken from
original Reddit posts, and the intro ends with the established segue. None of it
may restate, summarise or alter the story prose itself.

    python python/make_episode_packaging.py --episode episodes/episode_006
    python python/make_episode_packaging.py --episode episodes/episode_014 --force
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import os
import random
import re
import sys
from pathlib import Path
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# local_llm lives in the parent System Breakers tree, next to the
# managed LM Studio Gemma 4 runtime it delegates to.
_SYS_BREAKERS = Path(r"F:/aaaaaVIBECODING/System Breakers")
if str(_SYS_BREAKERS) not in sys.path:
    sys.path.insert(0, str(_SYS_BREAKERS))
from drs_llm_config import configure_drs_llm
configure_drs_llm()
from local_llm import text as _local_llm_text

DEFAULT_OUTRO = (
    "That's all the stories for this episode. Leave a like if you enjoyed them, "
    "comment what you thought about these stories, and subscribe for more Deleted "
    "Reddit Stories. Thanks for watching, and I'll see you in the next episode."
)

DISTURBING_WORDS = ["sad", "deranged", "disturbing", "disgusting", "horrific", "traumatic", "tragic", "unsettling", "grim", "shocking"]
DISTURBING_EXCLAMATIONS = ["my lord", "far out", "my god", "by golly", "yikes", "good grief", "my goodness", "holy cow", "goodness gracious me"]

SPLIT_NODE_SUBSCRIBER_GOAL = 1000
SPLIT_NODE_SUBSCRIBER_DEADLINE = "February 1, 2027"


def _subscriber_goal_cta(current_subscribers: int) -> str:
    count = int(current_subscribers)
    if count < 0:
        raise ValueError("YouTube API returned an invalid subscriber count")
    return (
        f"We're currently at {count:,} subscribers. Our BIG GOAL is to reach "
        f"{SPLIT_NODE_SUBSCRIBER_GOAL:,} subscribers by {SPLIT_NODE_SUBSCRIBER_DEADLINE}, "
        "before YouTube monetization requirements go up, so please support us as "
        "we race towards this goal!"
    )


INTRO_GREETING = "Hey everyone, and Welcome back to Split Node."


def _confession_cta(stories: list[dict] | None = None, surface: str = "spoken") -> str:
    """Choose a confession-specific CTA deterministically but vary it by episode."""
    titles = "|".join(str(s.get("title") or "") for s in (stories or []))
    slot = int(hashlib.sha256((surface + "|" + titles).encode("utf-8")).hexdigest()[:8], 16)
    options = {
        "description": [
            "Subscribe for more Reddit confessions! Have a confession of your own? Submit it at SplitNode.com.au.",
            "More Reddit confessions are coming, so subscribe. Want to share your own? Submit your confession at SplitNode.com.au.",
            "Subscribe for more Reddit confessions, and send us a confession of your own at SplitNode.com.au.",
        ],
        "pinned": [
            "HAVE A CONFESSION OF YOUR OWN?\n\nSubmit your confession here:",
            "GOT A CONFESSION TO SHARE?\n\nSend us your confession:",
            "YOUR CONFESSION COULD BE NEXT.\n\nSubmit it here:",
        ],
        "spoken": [
            "Have a confession of your own? Submit it to Split Node for a future episode.",
            "If you have a confession to share, send it to Split Node for a future episode.",
            "Want to tell your own story? Submit your confession to Split Node.",
        ],
    }
    choices = options[surface]
    return choices[slot % len(choices)]


def _is_confessions_episode_dir(ep: Path) -> bool:
    try:
        kind = str(json.loads((ep / "episode_kind.json").read_text(encoding="utf-8")).get("kind") or "")
    except (OSError, ValueError, TypeError):
        return False
    return "confession" in kind.casefold()


def _insert_subscriber_cta(intro: str, current_subscribers: int) -> str:
    """Insert a fixed, API-grounded CTA immediately before the closing sentence."""
    import re as _re
    text = str(intro or "").strip()
    cta = _subscriber_goal_cta(current_subscribers)
    boundaries = list(_re.finditer(r"(?<=[.!?])\s+", text))
    if boundaries:
        at = boundaries[-1].start()
        result = text[:at].rstrip() + " " + cta + " " + text[at:].lstrip()
    else:
        result = (text + " " + cta).strip()
    if cta.casefold() not in result.casefold():
        raise RuntimeError("fixed subscriber CTA was not inserted verbatim")
    return result

WARNING_BANK = [
    "Warning: This episode contains disturbing horror, graphic descriptions, and themes involving violence and death. Viewer discretion is advised.",
    "Warning: The stories in this episode deal with obsession, stalking and death. Some listeners will find them genuinely upsetting.",
    "Warning: This episode contains distressing horror, body horror descriptions and references to violence. Please look after yourself.",
    "Warning: These stories contain graphic horror, unsettling imagery and themes of loss. Viewer discretion is strongly advised.",
    "Warning: This episode gets under the skin. It contains disturbing horror, graphic descriptions and themes some viewers will find distressing.",
    "Warning: What follows is grim. Expect graphic horror, disturbing themes and moments of real dread. Viewer discretion is advised.",
]

ORIGINAL_SOURCE_MODE = "original-drgekoz"
ORIGINAL_INTRO_CUES = ["disturbing", "unsettling", "horrific", "terrifying"]


def _original_drgekoz_intro(stories: list[dict], summaries: list[str]) -> str:
    build_intro.last_cues = {
        "version": 3, "category": "original-fiction", "keywords": ORIGINAL_INTRO_CUES,
        "timed_text": "Intro resolved against fresh Whisper alignment",
    }
    return INTRO_GREETING + " This original story was written by Split Node, with the supplied text credited to Ads_Doctor_Melbourne. Get ready for something disturbing, unsettling, horrific, and just downright terrifying."


def _original_drgekoz_outro(stories: list[dict], summaries: list[str], recommendation: dict | None = None) -> str:
    recommendation = recommendation or {}
    context = "\n".join(
        f"Current story {i}: title={s.get('title') or '(untitled)'}; "
        f"verified summary={summaries[i-1] if i <= len(summaries) else '(not supplied)'}"
        for i, s in enumerate(stories, 1))
    if recommendation.get("title") and recommendation.get("url"):
        prompt = (
            "Write a concise, natural spoken outro for exactly one channel-original horror story written by Split Node. "
            "First include one brief personal thought about what lingered, grounded only in the current story summary. "
            "Then warmly recommend the supplied already-published Split Node horror story by mentioning its exact full-video title and inviting viewers to watch it next; tell them the link is in the pinned comment. "
            "Do not invent events, spoil endings, or say any URL aloud. Preserve the existing audience CTA: ask viewers to leave a like, comment what they thought about this story, and subscribe for more original horror from Split Node. "
            "Use singular references for the current story. Return spoken text only.\n"
            f"PUBLISHED recommendation (verified completed episode): {recommendation['title']}\n"
            f"Verified summary: {recommendation.get('summary') or '(not supplied)'}\nCurrent story context: {context}"
        )
        for _ in range(3):
            text = _clean(local_llm(prompt, temperature=0.7))
            low = text.casefold()
            personal = any(term in low for term in ("i wrote", "i kept thinking", "stayed with me", "personally", "i found", "what lingered with me", "what stayed with me"))
            if (text and recommendation['title'].casefold() in low and personal and
                    all(term in low for term in ("like", "comment", "subscribe")) and
                    not re.search(r"https?://|youtu\\.?be", text, re.I)):
                return text
            prompt += "\nRewrite: retain personal reflection, exact recommendation title, and like/comment/subscribe CTA. No spoken URL."
    if stories and str(stories[0].get("title", "")).casefold() == "the reader's den":
        text = "That was The Reader's Den. Personally, the idea of a place answering its reader is what lingered with me. Leave a like, comment what you thought about this story, and subscribe for more original horror from Split Node."
        if recommendation and recommendation.get("title"):
            text += f" If you want another story, watch {recommendation['title']}, linked in the pinned comment."
        return text
    prompt = (
        "Write a concise, natural spoken outro for exactly one channel-original horror story written by Split Node. "
        "Refer to the single story without inventing events or spoiling the ending. Use singular nouns and pronouns only, never say stories, tales, these, them, or they. "
        "Ask viewers to like, comment what they thought about this story, and subscribe for more original horror. "
        "Explicitly give one brief personal thought from the writer/narrator about what lingered after writing this story, grounded only in the supplied summary. "
        "No Reddit author shoutout or Reddit support request. Return spoken text only. Story context:\n" + context)
    for attempt in range(1, 4):
        text = _clean(local_llm(prompt, temperature=0.7))
        low = text.casefold()
        singular_ok = not re.search(r"\b(?:stories|tales|these|them|they|authors|writers)\b", low)
        personal = any(term in low for term in ("i wrote", "i kept thinking", "stayed with me", "personally", "i found", "what lingered with me", "what stayed with me"))
        if not text or not all(term in low for term in ("like", "comment", "subscribe", "original")) or not singular_ok or not personal:
            prompt += "\nRewrite: one original story, singular references, like/comment/subscribe, personal reflection with I/me/my."
            continue
        return text
    raise RuntimeError("Gemma 4 original-story outro failed singularity/personal-reflection/CTA validation after 3 attempts")


def _published_recommendation(ep: Path, current_stories: list[dict] | None = None,
                              summaries: list[str] | None = None) -> dict | None:
    """Pick a published long-form video from the GitHub completed-episodes list.

    Prefer thematic/story overlap; if none scores above zero, choose randomly
    from the remaining eligible published episodes.
    """
    candidates_path = ROOT / "web" / "repo" / "completed_episodes.json"
    if not candidates_path.exists():
        candidates_path = ROOT / "web-export" / "completed_episodes.json"
    try:
        payload = json.loads(candidates_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    rows = payload.get("episodes", []) if isinstance(payload, dict) else []
    current = current_stories if current_stories is not None else load_stories(ep)
    current_keys = {(str(s.get("author") or "").casefold(),
                     re.sub(r"\W+", " ", str(s.get("title") or "").casefold()).strip())
                    for s in current}
    current_text = " ".join([str(s.get("title") or "") + " " + str(s.get("sub") or s.get("subreddit") or "")
                             for s in current] + [str(x) for x in (summaries or [])]).casefold()
    stop = {"about", "after", "again", "also", "been", "before", "being", "from", "have", "into", "just", "more", "only", "other", "over", "reddit", "scary", "story", "stories", "that", "their", "there", "these", "they", "this", "those", "through", "when", "where", "which", "while", "with", "would", "your", "you", "the", "and", "for", "are", "was", "were", "what", "why", "how", "then", "than", "its", "it's"}
    current_terms = {w for w in re.findall(r"[a-z0-9]+", current_text) if len(w) > 2 and w not in stop}
    eligible = []
    for video in rows:
        if not isinstance(video, dict):
            continue
        video_id = str(video.get("youtube_id") or video.get("video_id") or "").strip()
        title = str(video.get("title") or video.get("video_title") or "").strip()
        published = str(video.get("published_at") or "").strip()
        if (not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) or not title or not published
                or "short" in title.casefold()):
            continue
        stories = video.get("stories") or []
        if any((str(s.get("author") or "").casefold(),
                re.sub(r"\W+", " ", str(s.get("title") or "").casefold()).strip()) in current_keys
               for s in stories):
            continue
        text = " ".join([title] + [str(s.get("title") or "") + " " + str(s.get("subreddit") or s.get("sub") or "")
                                  for s in stories]).casefold()
        terms = {w for w in re.findall(r"[a-z0-9]+", text) if len(w) > 2 and w not in stop}
        overlap = len(current_terms & terms)
        same_sub = bool({str(s.get("sub") or s.get("subreddit") or "").casefold() for s in current} &
                        {str(s.get("subreddit") or s.get("sub") or "").casefold() for s in stories} - {""})
        score = overlap + (0.5 if same_sub else 0.0)
        url = f"https://www.youtube.com/watch?v={video_id}"
        eligible.append({"title": title, "video_title": title, "video_id": video_id,
                         "url": url, "published_at": published,
                         "similarity_score": score})
    if not eligible:
        return None
    best = max(item["similarity_score"] for item in eligible)
    if best > 0:
        return random.choice([item for item in eligible if item["similarity_score"] == best])
    return random.choice(eligible)



def is_verified_published_recommendation(ep: Path, recommendation: dict | None) -> bool:
    """Require the saved link/title to resolve to a recorded, already-published long-form video."""
    if not isinstance(recommendation, dict):
        return False
    video_id = str(recommendation.get("video_id") or "")
    title = str(recommendation.get("title") or "")
    url = str(recommendation.get("url") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) or not title or url != f"https://www.youtube.com/watch?v={video_id}":
        return False
    ledger_path = ROOT / "web" / "repo" / "completed_episodes.json"
    if not ledger_path.exists():
        ledger_path = ROOT / "web-export" / "completed_episodes.json"
    try:
        rows = json.loads(ledger_path.read_text(encoding="utf-8")).get("episodes", [])
    except (OSError, ValueError, TypeError):
        return False
    return any(
        str(video.get("youtube_id") or video.get("video_id") or "") == video_id
        and str(video.get("title") or video.get("video_title") or "") == title
        and bool(video.get("published_at"))
        and "short" not in title.casefold()
        for video in rows if isinstance(video, dict)
    )


def select_published_recommendation(ep: Path, current_stories: list[dict] | None = None,
                                   summaries: list[str] | None = None) -> dict | None:
    return _published_recommendation(ep, current_stories, summaries)


def pinned_comment_text(recommendation: dict | None, confession: bool = False,
                        stories: list[dict] | None = None) -> str:
    if confession:
        prompt, submission = _confession_cta(stories, "pinned").split("\n\n", 1)
        text = (f"{prompt}\n\n{submission}\n"
                "https://splitnode.com.au\n\n"
                "Enjoyed this episode? Subscribe for more Reddit confessions:\n"
                "www.youtube.com/@SplitNode?sub_confirmation=1\n\n"
                "Support the channel: buymeacoffee.com/splitnode\n\n"
                "Which confession stayed with you? Tell me below.")
    else:
        text = (
            "HAVE A SCARY STORY OF YOUR OWN?\n\n"
            "Submit your story here:\n"
            "https://splitnode.com.au\n\n"
            "Enjoyed this episode? Subscribe for more deleted Reddit horror stories, one click:\n"
            "www.youtube.com/@SplitNode?sub_confirmation=1\n\n"
            "Support the channel: buymeacoffee.com/splitnode\n\n"
            "Which story hit hardest? Tell me below."
        )
    if recommendation and recommendation.get("url"):
        text += f"\n\nReady for the next one?\n{recommendation['url']}"
    return text






_REASONING_MARKERS = (
    "thinking process", "analyze the request", "analyze the source material",
    "drafting -", "drafting:", "output contract", "final polish",
    "attempt 1", "attempt 2", "word count check", "review against constraints",
    "here's a thinking", "here is a thinking", "let me draft", "step 1",
)


def _strip_reasoning(text: str) -> str:
    """Keep the final blurb when the local model thinks out loud.

    Reasoning-style local models answer the packaging prompt with an entire
    chain of thought. Previously that whole transcript became the YouTube
    description. Blocks that read like planning are dropped, and when nothing
    clean survives the caller falls back to its deterministic sentence.
    """
    raw = str(text or "")
    if not any(marker in raw.casefold() for marker in _REASONING_MARKERS):
        return raw
    blocks = re.split(r"\n\s*\n", raw)
    clean: list[str] = []
    for block in blocks:
        low = block.casefold()
        if any(marker in low for marker in _REASONING_MARKERS):
            continue
        if re.match(r"(?i)^\s*(\d+[.)]|[-*•])\s", block):
            continue
        words = len(block.split())
        if 10 <= words <= 90:
            clean.append(block.strip())
    return clean[-1] if clean else ""


def local_llm(prompt: str, temperature: float = 0.85, timeout: int = 300,
              task: str = "episode_packaging", story_kind: str | None = None,
              output_contract: str | None = None) -> str:
    from drs_system_prompts import build_prompt, messages_for_llm
    from drs_llm_config import configure_drs_llm
    configure_drs_llm()
    messages = messages_for_llm(build_prompt(task, prompt, story_kind=story_kind,
                                             output_contract=output_contract))
    return _local_llm_text(messages, max_tokens=2200,
                           temperature=temperature, timeout=timeout)

lmstudio = local_llm  # legacy alias


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip().strip('"').strip()
    return text


def _sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s])


_TRANSITION_PROMPT_MARKERS = (
    "task profile:", "author mention:", "story context:", "drafting dialogue:",
    "constraints:", "plan:", "goal:", "return only dialogue", "write one varied",
)


def _transition_prompt_leak(text: str) -> bool:
    low = str(text or "").casefold()
    return any(marker in low for marker in _TRANSITION_PROMPT_MARKERS)


def _transition_is_usable(text: str) -> bool:
    return bool(text and len(text) <= 420 and 1 <= _sentences(text) <= 3
                and len(text.split()) >= 5 and not _transition_prompt_leak(text))


def _author_handle(author: str) -> str:
    name = str(author or "").strip()
    if name.casefold().startswith("u/"):
        name = name[2:]
    return f"u/{name}" if name else ""


def _fallback_transition(nxt: dict, author: str, part: int | None = None,
                         same_author: bool = False) -> str:
    handle = _author_handle(author)
    if part is not None and same_author and handle:
        return (f"This next story continues with part {part} from the same author, "
                f"{handle}. Let's find out what happens next.")
    if part is not None:
        return f"This next story continues with part {part}. Let's find out what happens next."
    if same_author and handle:
        return f"This next story is another one from the same author, {handle}. Let's see where it goes."
    return "That story stays with you. Next up, another story deserves a moment of its own."


def load_stories(ep: Path) -> list[dict]:
    stories = []
    for f in sorted(ep.glob("story_*.json")):
        if "_comments" in f.name:
            continue
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        paragraphs = d.get("paragraphs") or []
        transcript = ep / f"{f.stem}_transcript.txt"
        if not paragraphs and transcript.is_file():
            paragraphs = [transcript.read_text(encoding="utf-8", errors="replace")]
        if not paragraphs:
            continue
        stories.append({
            "index": len(stories) + 1,
            "file": str(f),
            "title": _clean(d.get("title")),
            "author": _clean(d.get("author")),
            "subreddit": _clean(d.get("subreddit") or d.get("display_subreddit")),
            "source_url": d.get("source_url") or "",
            "video_type": d.get("video_type") or "",
            "words": sum(len(str(p).split()) for p in paragraphs),
        })
    if not stories:
        # Custom episodes may only carry a transcript plus config.
        for f in sorted(ep.glob("story_*_transcript.txt")):
            stories.append({"index": len(stories) + 1, "file": str(f), "title": "",
                            "author": "", "subreddit": "", "source_url": "",
                            "words": len(f.read_text(encoding="utf-8").split())})
    return stories


def story_summary(ep: Path, story: dict) -> str:
    text = ""
    src = Path(story["file"])
    if src.suffix == ".json":
        try:
            d = json.loads(src.read_text(encoding="utf-8"))
            text = "\n\n".join(str(p) for p in (d.get("paragraphs") or []))
        except Exception:
            text = ""
    if not text:
        transcript = ep / f"story_{story['index']:02d}_transcript.txt"
        if transcript.exists():
            text = transcript.read_text(encoding="utf-8")
    text = text[:8000]

    def _summarise(word_budget: int, temperature: float) -> str:
        ask = (
            "Summarise this horror story for a narrator who has just finished reading it on air.\n"
            f"Return only 2 sentences, maximum {word_budget} words total.\n"
            "Sentence 1: what the story was about and what made it work.\n"
            "Sentence 2: the one detail that was the most unsettling.\n"
            "Do not quote the story, do not use markdown, do not add commentary.\n\n"
            f"Title: {story['title']}\n\n{text}"
        )
        # The local Gemma writes its plan out loud when the envelope carries no
        # output contract, which the validator then rejects. Pin the contract and
        # keep the same reasoning-stripping path the description blurb already uses.
        raw = local_llm(ask, temperature=temperature, output_contract=(
            "Return exactly two sentences and nothing else. No labels, no numbering, "
            "no headings, no restating the task or its constraints, no plan, no "
            "analysis, no word counts, no markdown."))
        return _clean(_strip_reasoning(raw))

    def _acceptable(candidate: str) -> bool:
        # Reject internal analysis/drafting leakage instead of storing it in the
        # transition summary, then spoken outro, or reusing a corrupt cache.
        return bool(candidate and not _transition_prompt_leak(candidate)
                    and not re.search(r"\b(?:execution|constraints|drafting|plan|sentence\s*1|sentence\s*2|final\s+check|word\s+count)\s*:", candidate, re.I)
                    and len(candidate.split()) <= 45 and _sentences(candidate) == 2)

    for word_budget, temperature in ((40, 0.3), (34, 0.25)):
        clean = _summarise(word_budget, temperature)
        if _acceptable(clean):
            return clean
    return ""


def final_story_material(ep: Path, stories: list[dict]) -> str:
    """The FINAL story's title and body, for grounding the warning (ep18+).

    The warning must be derived from the last story of the episode, so the
    prompt needs that story's actual text - not just the episode's title list,
    which is what made every episode's warning read the same.
    """
    if not stories:
        return ""
    last = stories[-1]
    title = (last.get("title") or "").strip()
    body = ""
    # `load_stories` carries the story JSON path, so the sibling transcript is
    # one substitution away. Fall back to the story's own JSON text if the
    # packaged transcript is missing.
    src = Path(last["file"]) if last.get("file") else None
    if src is not None:
        stem = src.with_suffix("")
        for cand in (Path(str(stem) + "_transcript.txt"), src):
            if cand.exists():
                body = cand.read_text(encoding="utf-8", errors="replace")
                break
    if not body and src is not None and src.exists():
        try:
            d = json.loads(src.read_text(encoding="utf-8"))
            paras = d.get("paragraphs") or []
            if isinstance(paras, list):
                body = "\n\n".join(str(p) for p in paras)
            else:
                body = str(paras)
        except Exception:
            body = ""
    body = re.sub(r"\s+", " ", body).strip()
    # A long transcript buries the prompt; the closing paragraphs carry the
    # horror the warning has to name, so keep the head and the tail.
    if len(body) > 2600:
        body = body[:1300].rstrip() + " ... " + body[-1300:].lstrip()
    return f"FINAL STORY TITLE: {title}\nFINAL STORY TRANSCRIPT: {body}" if body else f"FINAL STORY TITLE: {title}"


def build_original_intro(transcript_path: Path, display_author: str = "Ads_Doctor_Melbourne",
                         current_subscribers: int | None = None) -> str:
    """Write neutral, source-faithful original-fiction intro copy plus live CTA."""
    if current_subscribers is None:
        from youtube_subscriber_count import fetch_split_node_subscribers
        current_subscribers = fetch_split_node_subscribers()["subscriber_count"]
    intro = (INTRO_GREETING + " This original story was written by Split Node, "
             f"with the supplied text credited to {display_author}. Get ready for something disturbing, "
             "unsettling, horrific, and just downright terrifying. "
             "Please like, comment what you thought, and subscribe for more stories.")
    return _insert_subscriber_cta(intro, current_subscribers)


def build_warning(ep: Path, stories: list[dict]) -> str:
    material = final_story_material(ep, stories)
    titles = "; ".join(s["title"] for s in stories if s["title"])
    raw = local_llm(
        "Write ONE YouTube content warning for a horror story narration episode.\n"
        "It must be grounded in the FINAL story of the episode (given below) so it "
        "feels specific to these stories and never repeats another episode.\n"
        "Rules:\n"
        "- start with exactly 'Warning:'\n"
        "- one or two sentences, under 40 words\n"
        "- name the SPECIFIC kinds of content this episode actually contains "
        "(drawn from the final story: violence, death, grief, obsession, "
        "self-harm, animal harm, illness, the supernatural) WITHOUT describing "
        "any actual scene, and WITHOUT revealing how the story ends\n"
        "- do not write generic filler like 'disturbing themes'; say what is "
        "actually in the story\n"
        "- do not copy these examples verbatim:\n"
        + "\n".join(f"    {w}" for w in WARNING_BANK)
        + "\n- no markdown, return the sentence only\n\n"
        f"{material}\n\nAll episode stories: {titles or 'several Reddit horror stories'}"
    )
    warning = _clean(raw)
    if not warning.lower().startswith("warning") or _sentences(warning) > 2 or len(warning) > 260:
        # Deterministic, non-repeating fallback: pick the bank entry this episode
        # has not used before.
        used = set()
        for p in ep.parent.glob("episode_*/narrative_config.json"):
            try:
                used.add(json.loads(p.read_text(encoding="utf-8")).get("warning", ""))
            except Exception:
                pass
        warning = next((w for w in WARNING_BANK if w not in used), WARNING_BANK[0])
    return warning


def episode_theme_for(episode_dir=None, episode_number=None) -> str:
    """The episode's story THEME (creepypasta, released_files, ...), or ""."""
    try:
        import episode_queue as EQ
        n = episode_number
        if n is None and episode_dir is not None:
            m = re.search(r"(\d+)", pathlib.Path(str(episode_dir)).name)
            n = int(m.group(1)) if m else None
        if n is not None:
            t = EQ.episode_theme(int(n))
            if t:
                return t
    except Exception:  # noqa: BLE001
        pass
    try:
        cfg = pathlib.Path(str(episode_dir)) / "narrative_config.json"
        if cfg.exists():
            return str(json.loads(cfg.read_text(encoding="utf-8")).get("video_type") or "")
    except Exception:  # noqa: BLE001
        pass
    return ""


def intro_frame_brief(theme: str, confession: bool) -> str:
    """The reality-frame paragraph the intro LLM must honour for this type.

    Joe's rule: we KNOW submitted stories are fiction, but the intro never says so.
    It says we cannot verify anything and that we are treating it as real just in
    case. Released/leaked-document stories additionally get evidence-room staging.
    """
    if confession:
        return ("Frame these as real people's own confessions, shared honestly. Say plainly that we cannot "
                "verify them either, but we are taking them at their word. Be compassionate. ")
    try:
        import video_types as VT
        spec = VT.intro_for(theme or "creepypasta")
    except Exception:  # noqa: BLE001
        spec = {}
    label = str(spec.get("type_label") or spec.get("label") or "Reddit stories")
    if spec.get("reality_frame") == "creepypasta_fandom":
        # Joe, 2026-10-15: the intro/outro for a CreepyPasta Fandom
        # Wiki episode mentions ONLY "CreepyPasta" - never "Fandom",
        # never "Wiki", never "CreepyPasta Wiki". The exact story
        # origin lives in the YouTube description via the per-story
        # wiki link instead. Keep the frame simple.
        return ("Present this as a CreepyPasta - a full-length horror story. "
                "Say plainly that we cannot verify any of it, that we do not "
                "know who wrote it or whether any of it happened, and that we "
                "are going to treat it as real just in case. Never call it "
                "fiction and never claim it has been proven. Do NOT mention "
                "where the story came from, do not say wiki, fandom, or "
                "CreepyPasta Wiki - just call it a CreepyPasta. ")
    if spec.get("reality_frame") == "documented":
        return (f"Present these as {label} - recovered, leaked or declassified material: documents, case files, "
                "incident reports, transcripts or recordings that were handed to the channel. Make clear we have "
                "NOT changed them and that this is how they were found. Say plainly that none of it can be "
                "verified and that we are treating it as real just in case. "
                "DELIVERY (tone only - never say these words out loud): flat, procedural, unhurried, "
                "unemotional. Do not utter the words cold, procedural, evidence room, sugarcoating or "
                "embellishment; simply sound that way. ")
    return (f"Present these as {label} that were sent in to the channel. Say plainly that we cannot verify any of "
            "it, that we do not know who wrote it or whether it happened, and that we are going to treat it as "
            "real just in case. Never call it fiction and never claim it has been proven. ")


def _build_payoff_cold_open(stories: list[dict], summaries: list[str] | None = None) -> str:
    """Deprecated compatibility helper: standalone cold opens are not generated."""
    del stories, summaries
    return ""


def _prepend_cold_open(intro: str, cold_open: str = "") -> str:
    """Deprecated compatibility helper: preserve only the greeting-led intro."""
    del cold_open
    return str(intro or "")


def _build_resume_safe_intro(stories: list[dict], subscriber_count: int, confession: bool) -> str:
    """Deterministic valid intro used only to recover a failed package retry."""
    fandom_episode = _is_fandom_episode(stories)
    category = "disturbing confessions" if confession else ("CreepyPasta story" if fandom_episode else "Reddit stories")
    opening = (INTRO_GREETING + " Tonight, we have a long, unsettling journey through "
               f"{category}. ")
    middle = (("This story is unsettling, grim, shocking, and just downright disturbing. " if fandom_episode else
              "These accounts are unsettling, grim, shocking, and just downright disturbing. ")
             + "Thank you for joining us. Please like, comment what you thought, and subscribe for more. "
             + ("Thank you for sharing this CreepyPasta story and your thoughtful comments with this community. " if fandom_episode else
                "Thank you for sharing these Reddit stories and thoughtful comments with this community. ")
             + "Lock your doors, pour something warm, and settle in.")
    intro = opening + middle
    if confession:
        intro = intro.replace("these accounts", "these confessions")
    return _insert_subscriber_cta(intro, subscriber_count)


def build_intro(stories: list[dict], source_mode: str, episode_seconds: float = 7200, confession: bool = False, subscriber_goal: int = SPLIT_NODE_SUBSCRIBER_GOAL, goal_timeframe: str = SPLIT_NODE_SUBSCRIBER_DEADLINE, current_subscriber_count: int | None = None, theme: str = "", story_summaries: list[str] | None = None, story_notes: str = "") -> str:
    """LLM-writes each intro; the live subscriber CTA is inserted verbatim."""
    if current_subscriber_count is None:
        from youtube_subscriber_count import fetch_split_node_subscribers
        current_subscriber_count = fetch_split_node_subscribers()["subscriber_count"]
    current_subscriber_count = int(current_subscriber_count)
    build_intro.last_cold_open = ""
    if source_mode == ORIGINAL_SOURCE_MODE:
        original_intro = _original_drgekoz_intro(stories, story_summaries or [])
        build_intro.last_cues.update({"subscriber_count": current_subscriber_count,
                                      "subscriber_goal": SPLIT_NODE_SUBSCRIBER_GOAL,
                                      "subscriber_deadline": SPLIT_NODE_SUBSCRIBER_DEADLINE,
                                      "subscriber_count_source": "youtube_data_api_v3",
                                      "subscriber_cta": _subscriber_goal_cta(current_subscriber_count)})
        return _insert_subscriber_cta(original_intro, current_subscriber_count)
    import random
    # float() everywhere: max(1, 0.5) returns the INT 1, and `1 .is_integer()` is
    # an AttributeError - which killed every episode whose derived runtime under
    # an hour (EP26/EP27).
    hours=float(max(1.0, round(float(episode_seconds)/3600*2)/2))
    duration_label=(str(int(hours)) if hours.is_integer() else str(hours))+" hour"+("" if hours==1 else "s")
    fandom_theme = theme == "creepypasta_fandom_wiki"
    kind="confessions" if confession else ("CreepyPasta story" if fandom_theme else "stories")
    opening_negative="disturbing" if confession else random.choice(DISTURBING_WORDS)
    exclamation=random.choice(DISTURBING_EXCLAMATIONS)
    word_pool=[w for w in DISTURBING_WORDS
               if w.casefold()!=opening_negative.casefold()
               and not re.search(r"(?<![\w-])"+re.escape(w)+r"(?![\w-])", exclamation, re.I)]
    cue_words=random.sample(word_pool,4)
    category_instruction=("Identify these as some of the most disturbing confessions and show compassionate nuance." if confession else
                          "Present this as one full-length CreepyPasta story; do not describe it as a Reddit post." if fandom_theme else
                          "Introduce these as Reddit stories.")
    episode_source_line=(f"Mention that this is one full-length CreepyPasta story, approximately {duration_label} long. "
                         if fandom_theme else
                         f"Mention about {duration_label} of {opening_negative} Reddit {kind}. ")
    subscriber_cta = _subscriber_goal_cta(current_subscriber_count)
    # Payoff-first cold open was generated once before mode-specific intro creation.

    # CreepyPasta Fandom Wiki episodes: the author/side notes are
    # CONTEXT ONLY for the intro writer - they shape how the intro
    # is framed but are never spoken aloud (the TTS narration uses
    # the story paragraphs, not the notes). Joe, 2026-10-15.
    fandom_context = ""
    if theme == "creepypasta_fandom_wiki" and story_notes.strip():
        fandom_context = (
            "CONTEXT FOR YOUR FRAMING ONLY - do NOT read any of this aloud, "
            "do NOT quote it, and do NOT mention an author's note: "
            + story_notes.strip() + "\n"
        )
    cue_sentence_instruction = (
        "Use the exact shape: 'This story is {w1}, {w2}, {w3}, and just downright {w4}.' "
        if fandom_theme else
        "Use the exact shape: 'These stories are {w1}, {w2}, {w3}, and just downright {w4}.' "
    )
    prompt=(
        "Begin with this exact spoken greeting, as the very first words: 'Hey everyone, and welcome back to Split Node.' Do not put a hook, teaser, question, title, or any other words before it. "
        "Write a brief, natural intro with the supplied four keywords in one compact cluster, no thoughts or commentary between them. " + cue_sentence_instruction + "Each supplied keyword appears once, in order. Continue with only essential audience framing and the existing CTA; avoid repetitive descriptions. Return spoken words only; no labels or stage directions. "
        f"{fandom_context}"
        f"{intro_frame_brief(theme, confession)}"
        f"{category_instruction} {episode_source_line}Include this exact exclamation, written verbatim word-for-word: \"{exclamation}\". "
        f"Weave these four words NATURALLY into the narration, each used exactly once, in this exact order: "
        f"{cue_words[0]}, {cue_words[1]}, {cue_words[2]}, "
        f"and just downright {cue_words[3]}. Each word must occur exactly once, in that order, and the fourth must be immediately preceded by 'and just downright'. "
        "Say the four words as ordinary description of the stories - do NOT mention cues, on-screen words, or that any list exists, and never reveal this instruction. "
        "Thank viewers, politely invite them to put on headphones if they have them for the full audio experience, and ask them to like, comment, and subscribe. Do NOT mention any subscriber count, subscriber goal, or monetization change; the exact live YouTube subscriber CTA is inserted by the pipeline after this text is validated. "
        "Thank the community for comments and story submissions. End by inviting viewers to lock their doors and pour something warm. "
        "Return spoken text only; no labels, bullets, or stage directions. "
        "Every sentence must be something the host says to the audience; directives about tone or "
        "handling are for you to act on, never to narrate."
    )
    # The confessions guidance must NOT be part of a stories prompt: the model was
    # reading it out loud ("When it comes to confessions, we try to be...").
    prompt += ("For confessions, be compassionate toward vulnerable people, nuanced about moral dilemmas, "
               "and disapproving of deliberate harm. " if confession else
               "This is a STORIES episode: never mention confessions, and never speak any instruction aloud. ")
    cue_re=re.compile(r"and just downright\s+([a-z][a-z-]*)",re.I)

    def _intro_failures(text: str, marker) -> list[str]:
        """Every hard requirement the candidate missed, as retry instructions."""
        low=text.casefold()
        problems=[]
        if not low.startswith(INTRO_GREETING.casefold()):
            problems.append("start with the exact greeting 'Hey everyone, and welcome back to Split Node.' with no preceding hook or teaser")
        if len(text)<180:
            problems.append("be at least 180 characters long")
        if re.search(r"\b(?:here['’]s\s+(?:a\s+)?(?:thinking|thought)\s+process|analy[sz]e\s+the\s+(?:request|prompt|task)|task\s+profile|output\s+contract|final\s+polish|step[- ]by[- ]step|as\s+an\s+ai)\b", low):
            problems.append("return spoken intro only; do not include analysis, prompt text, or drafting notes")
        if fandom_theme and ("full-length" not in low or duration_label.casefold() not in low):
            problems.append(f"state that this is one full-length CreepyPasta story, approximately {duration_label} long")
        if not confession and "confession" in low:
            problems.append("do NOT mention confessions - this is a stories episode")
        required_words = ("like", "comment", "subscribe", "headphone")
        for word in required_words:
            if word not in low:
                problems.append(f"contain the word '{word}'")
        if fandom_theme and "reddit" in low:
            problems.append("do not describe this CreepyPasta Wiki story as Reddit content")
        elif not fandom_theme and "reddit" not in low:
            problems.append("contain the word 'reddit'")
        if exclamation.casefold() not in low:
            problems.append(f'contain this exact exclamation, written verbatim: "{exclamation}"')
        counts={w:len(re.findall(r"(?<![\w-])"+re.escape(w)+r"(?![\w-])",text,re.I)) for w in cue_words}
        for word in cue_words:
            if counts[word]!=1:
                problems.append(f"use the cue word '{word}' exactly once (it used it {counts[word]} time(s))")
        if marker is None:
            problems.append(f"include the phrase 'and just downright {cue_words[3]}' verbatim")
        else:
            if marker.group(1).casefold()!=cue_words[3].casefold():
                problems.append(f"end the cue with 'and just downright {cue_words[3]}' (it wrote '{marker.group(1)}' instead)")
            ordered=(all(low.find(w)>=0 for w in cue_words[:3])
                     and low.find(cue_words[0])<low.find(cue_words[1])<low.find(cue_words[2])<marker.start())
            if not ordered:
                problems.append("place the four cue words in this exact order: "
                                +", ".join(cue_words[:3])+f", then 'and just downright {cue_words[3]}'")
        if re.search(r"\bsubscriber(?:s)?\b|\bmonetization\b", low):
            problems.append("do not mention subscriber counts, goals, or monetization; the pipeline inserts the fixed live YouTube CTA")
        for word in ("lock","door","warm"):
            if word not in low:
                problems.append(f"end by inviting viewers to lock their doors and pour something warm (missing the word '{word}')")
        return problems

    retry_hint=""
    for attempt in range(1,9):
        intro=_clean(local_llm(prompt+retry_hint,temperature=0.75 if attempt==1 else 0.6))
        marker=cue_re.search(intro)
        problems=_intro_failures(intro,marker)
        if not problems:
            intro = _insert_subscriber_cta(intro, current_subscriber_count)
            build_intro.last_cues={"version":3,"duration_label":duration_label,"category":kind,"opening_negative":opening_negative,"exclamation":exclamation,"keywords":cue_words,"subscriber_count":current_subscriber_count,"subscriber_goal":SPLIT_NODE_SUBSCRIBER_GOAL,"subscriber_deadline":SPLIT_NODE_SUBSCRIBER_DEADLINE,"subscriber_count_source":"youtube_data_api_v3","subscriber_cta":subscriber_cta,"timed_text":"exact words verified; timings resolved against fresh Whisper alignment"}
            return intro
        # Hand the model its own mistakes: a small/quantised model drops one
        # requirement per pass, so a generic re-roll rarely converges. Each
        # retry appends the exact list of unmet requirements.
        retry_hint=("\n\nYour previous reply was rejected as an intro. Rewrite it so it DOES satisfy every "
                    "requirement, in particular it must: "+"; ".join(problems)+". Copy the quoted strings verbatim.")
    # If the constrained model still misses after retries, use a deterministic
    # contract-compliant copy rather than failing the entire episode package.
    cue_subject = "this story is" if fandom_theme else "these accounts are"
    source_thanks = ("Thank you for joining us for this story. " if fandom_theme else
                     "Thank you for sharing these Reddit stories and thoughtful comments with this community. ")
    opener = (f"Tonight, we have one full-length CreepyPasta story, approximately {duration_label} long. "
              if fandom_theme else f"Tonight, we have a long journey through {kind}. ")
    fallback = (
        f"{INTRO_GREETING} {opener}"
        f"{exclamation.capitalize()}, {cue_subject} {cue_words[0]}, {cue_words[1]}, {cue_words[2]}, "
        f"and just downright {cue_words[3]}. Thank you for spending part of your evening with us. "
        "Put on your headphones for the full audio experience, and please like, comment, and subscribe. "
        + source_thanks + "Lock your doors, pour something warm, and settle in."
    )
    fallback = _clean(fallback)
    marker = cue_re.search(fallback)
    problems = _intro_failures(fallback, marker)
    if problems:
        raise RuntimeError("deterministic intro fallback failed validation: " + "; ".join(problems))
    intro = _insert_subscriber_cta(fallback, current_subscriber_count)
    build_intro.last_cues = {"version": 3, "duration_label": duration_label, "category": kind,
                             "opening_negative": opening_negative, "exclamation": exclamation,
                             "keywords": cue_words, "subscriber_count": current_subscriber_count,
                             "subscriber_goal": SPLIT_NODE_SUBSCRIBER_GOAL,
                             "subscriber_deadline": SPLIT_NODE_SUBSCRIBER_DEADLINE,
                             "subscriber_count_source": "youtube_data_api_v3",
                             "subscriber_cta": subscriber_cta,
                             "timed_text": "deterministic validated fallback; timings resolved against fresh Whisper alignment"}
    return intro


def _build_intro_legacy(stories: list[dict], source_mode: str, episode_seconds: float = 7200, confession: bool = False, subscriber_goal: int = SPLIT_NODE_SUBSCRIBER_GOAL, goal_timeframe: str = SPLIT_NODE_SUBSCRIBER_DEADLINE, current_subscriber_count: int | None = None) -> str:
    """Legacy LLM copy path; fixed live subscriber CTA remains pipeline-authored."""
    if current_subscriber_count is None:
        from youtube_subscriber_count import fetch_split_node_subscribers
        current_subscriber_count = fetch_split_node_subscribers()["subscriber_count"]
    import random
    hours=float(max(1.0, round(float(episode_seconds)/3600*2)/2))
    duration_label=(str(int(hours)) if hours.is_integer() else str(hours))+" hour"+("" if hours==1 else "s")
    kind="confessions" if confession else "stories"
    negative="disturbing" if confession else random.choice(DISTURBING_WORDS)
    mode_prompt=("Write a warm, friendly spoken opening introducing these as some of the most disturbing confessions. Vary wording; voice delivery warm and friendly while words may be dark or brooding. " if confession else "Write a warm, friendly spoken opening for a Reddit stories episode. Vary wording; voice delivery warm and friendly while words may be dark or brooding. ")
    prompt=(mode_prompt+f"Aim for about {duration_label}. Welcome listeners back. Include appreciation, like/comment/subscribe, but do NOT mention subscriber counts or goals because the pipeline inserts the live API-backed CTA verbatim. Thank viewers for community support and Reddit submissions. Include an exclamation and four distinct negative descriptors, with 'and just downright' immediately before descriptor four. Set the dark marathon mood: lock doors, pour something warm, get comfortable. For confession episodes, treat vulnerable people compassionately, use nuanced judgments, and clearly disapprove of deliberate harm. Return spoken text only. Category: {kind}")
    intro=_clean(local_llm(prompt))
    if len(intro)<180 or "subscribe" not in intro.casefold() or "like" not in intro.casefold() or not re.search(r"and just downright\s+\w+",intro,re.I):
        raise RuntimeError("LLM intro failed mandatory length/CTA/fourth-keyword phrase requirements; refusing canned fallback")
    marker=re.search(r"and just downright\s+([a-z][a-z-]*)",intro,re.I)
    preceding=[m.group(0).casefold() for m in re.finditer(r"\b(?:"+"|".join(map(re.escape,DISTURBING_WORDS))+r")\b",intro[:marker.start()],re.I)] if marker else []
    first_three=list(dict.fromkeys(preceding))[-3:]
    fourth=marker.group(1).casefold() if marker else ""
    cue_words=first_three+[fourth]
    if len(cue_words)!=4 or len(set(cue_words))!=4:
        raise RuntimeError(f"LLM intro did not produce four distinct timed negative keywords: {cue_words}")
    if re.search(r"\bsubscriber(?:s)?\b|\bmonetization\b", intro, re.I):
        raise RuntimeError("legacy intro included an LLM-authored subscriber claim; refusing it before the fixed live CTA")
    intro = _insert_subscriber_cta(intro, current_subscriber_count)
    build_intro.last_cues={"version":3,"duration_label":duration_label,"category":kind,"opening_negative":negative,"keywords":cue_words,"subscriber_count":int(current_subscriber_count),"subscriber_goal":SPLIT_NODE_SUBSCRIBER_GOAL,"subscriber_deadline":SPLIT_NODE_SUBSCRIBER_DEADLINE,"subscriber_count_source":"youtube_data_api_v3","subscriber_cta":_subscriber_goal_cta(current_subscriber_count),"timed_text":"LLM intro; cue timing from word alignment"}
    return intro


def _balance_quotes(text: str) -> str:
    """Close a quotation the model left open.

    A one-word story title can come back as `...the next one, "Eating.` - an
    unclosed quotation that the narrator then reads as a broken sentence. When
    the double-quote count is odd, close the quote before the final punctuation.
    """
    if not text:
        return text
    if text.replace("\u201c", '"').replace("\u201d", '"').count('"') % 2 == 0:
        return text
    stripped = text.rstrip()
    tail = ""
    while stripped and stripped[-1] in ".!?":
        tail = stripped[-1] + tail
        stripped = stripped[:-1]
    return f'{stripped}"{tail}'


def build_transitions(stories: list[dict], summaries: list[str], confession: bool = False) -> list[str]:
    out=[]
    for i in range(len(stories)-1):
        prev,nxt=stories[i],stories[i+1]
        author=str(nxt.get("author") or "").strip(); prev_author=str(prev.get("author") or "").strip()
        same=bool(author and prev_author and author.casefold()==prev_author.casefold())
        part=_part_number(nxt.get("title","")); prev_part=_part_number(prev.get("title",""))
        is_part=(part is not None and part>1 and (prev_part is None or part>prev_part))
        tone="warm and friendly delivery; spoken words may be emotionally appropriate"
        if is_part:
            prompt=(f"Write one varied, spoken transition into part {part} of a Reddit story. Explicitly say 'part {part}' and invite listeners to find out what happens next. "
                    f"The voice delivery is {tone}. Never invent story facts. Next title: {nxt.get('title','')}. Return only dialogue.")
            text=_clean(local_llm(prompt,temperature=0.75))
            handle=_author_handle(author)
            valid=( _transition_is_usable(text)
                    and f"part {part}" in text.casefold()
                    and "next" in text.casefold()
                    and (not same or (handle.casefold() in text.casefold()
                                      and "same author" in text.casefold())) )
            if not valid:
                text=_fallback_transition(nxt,author,part=part,same_author=same)
        elif same:
            prompt=(f"Write one varied, spoken transition that makes clear the next Reddit story is by the SAME AUTHOR as the previous story. "
                    f"Mention the username exactly as u/{author}. Say it is another story from that same author. "
                    f"The voice delivery is {tone}. Do not invent story facts. Previous title: {prev.get('title','')}. Next title: {nxt.get('title','')}. Return only dialogue.")
            text=_clean(local_llm(prompt,temperature=0.75))
            handle=_author_handle(author)
            if (not _transition_is_usable(text) or handle.casefold() not in text.casefold()
                    or "same author" not in text.casefold()):
                text=_fallback_transition(nxt,author,same_author=True)
        else:
            prompt=(f"Write 1-2 spoken sentences transitioning between Reddit posts. The narrator's delivery is {tone}. Vary phrasing. "
                    "For vulnerable confession writers show empathy; for deliberate harm allow clear disapproval without dehumanization or excusing harm. "
                    f"Never invent details. Previous: {summaries[i] if i<len(summaries) else ''}. Next title: {nxt.get('title','')}. "
                    f"Next summary: {summaries[i+1] if i+1<len(summaries) else ''}. Return dialogue only.")
            text=_balance_quotes(_clean(local_llm(prompt,temperature=0.75)))
            if not _transition_is_usable(text):
                text="That story stays with you. Next up, another story deserves a moment of its own."
        # Anchor each bridge to an explicit story direction.
        subject = "confession" if confession else "story"
        low = text.casefold().lstrip(" \"'“‘")
        if not low.startswith((f"that {subject}", f"this next {subject}")):
            text = f"This next {subject}, {nxt.get('title') or 'another one'}, is up now. {text}".strip()
        out.append(text)
    return out

def _build_transitions_legacy(stories: list[dict], summaries: list[str], confession: bool = False) -> list[str]:
    out=[]
    for i in range(len(stories)-1):
        prev,nxt=stories[i],stories[i+1]
        author=str(nxt.get("author") or "").strip(); prev_author=str(prev.get("author") or "").strip()
        same=bool(author and prev_author and author.casefold()==prev_author.casefold())
        part=_part_number(nxt.get("title","")); prev_part=_part_number(prev.get("title",""))
        if part and (prev_part is None or part>prev_part):
            text=f"Next up, we've got part {part}, so let's find out what happens next."
        elif same:
            text=f"Next up, we've got another great story from the same author as the previous story. {author}."
        else:
            tone="warm, friendly, empathetic and nuanced" if confession else "warm and friendly"
            prompt=(f"Write 1-2 spoken sentences transitioning from the previous Reddit post to the next. The narrator's delivery voice will be warm and friendly, but the words may convey any fitting emotion, including dark, brooding, sad, or disapproving. Vary phrasing. For vulnerable confession writers show empathy; for deliberate harm allow clear disapproval without dehumanization or excusing harm. Never invent details. Next author: {author or 'not supplied'}. Previous: {summaries[i] if i<len(summaries) else ''}. Next title: {nxt.get('title','')}. Next summary: {summaries[i+1] if i+1<len(summaries) else ''}. Return dialogue only.")
            text=_balance_quotes(_clean(local_llm(prompt)))
            if not text or _sentences(text)>3 or len(text)>420: text=f"That one stays with you. Next, {nxt.get('title') or 'another confession'} deserves a moment of its own."
        out.append(text)
    return out

def _is_fandom_story(story: dict) -> bool:
    return (str(story.get("video_type") or "").casefold() == "creepypasta_fandom_wiki"
            or "creepypasta.fandom.com" in str(story.get("source_url") or "").casefold())


def _is_fandom_episode(stories: list[dict]) -> bool:
    return bool(stories) and all(_is_fandom_story(story) for story in stories)


def build_episode_author_manifest(stories):
    """Stable author credits; a Fandom host label is not the story author's username."""
    return list(dict.fromkeys(str(s.get("author") or "").strip() for s in stories
                              if str(s.get("author") or "").strip() and not _is_fandom_story(s)))

def _part_number(title):
    m=re.search(r"\b(?:part|pt)\s*#?\s*(\d+)(?:\s*/\s*\d+)?\b",str(title or ""),re.I)
    return int(m.group(1)) if m else None


def build_outro(stories: list[dict], extended_personal: bool = False, confession: bool = False,
                source_mode: str = "", story_summaries: list[str] | None = None,
                episode_dir: Path | None = None, recommendation: dict | None = None) -> str:
    fandom_episode = _is_fandom_episode(stories)
    if fandom_episode:
        # Never pass a Fandom episode's outro through the LLM: it has returned
        # private reasoning and invented author/context text in spoken copy.
        # Keep the final voiceover factual, source-credited, and deterministic.
        return (
            "Thank you for listening to this CreepyPasta story. Please like the video, "
            "comment what you thought, and subscribe for more. The story text is reproduced "
            "verbatim from the CreepyPasta Wiki under the Creative Commons license identified "
            "on its source page. The source link and license details are in the description. "
            "Take care, and I will see you next time."
        )
    rec_ep = episode_dir or (Path(stories[0]["file"]).parent if stories and stories[0].get("file") else None)
    if recommendation is None and rec_ep is not None:
        recommendation = _published_recommendation(rec_ep, stories, story_summaries)
    if source_mode == ORIGINAL_SOURCE_MODE:
        return _original_drgekoz_outro(stories, story_summaries or [], recommendation)
    authors=build_episode_author_manifest(stories)
    author_names=", ".join("u/"+a for a in authors) or "the writers who shared these posts"
    kind="disturbing confessions" if confession else ("CreepyPasta story" if fandom_episode else "Reddit stories")
    recommendation_instruction = ""
    if recommendation and recommendation.get("title") and recommendation.get("url"):
        recommendation_instruction = (
            "Naturally recommend one similar story episode that is already published on this channel. "
            "State this exact YouTube video title without changing it: " + recommendation["title"] + ". "
            "Give a brief, inviting reason grounded only in the supplied candidate story title/context; do not speak the URL aloud. "
            "Tell viewers the linked recommendation is in the pinned comment.\n"
            f"Published video title: {recommendation['title']}\n"
            f"Story within that video: {recommendation.get('story_title') or '(title only)'}\n"
            f"Candidate context: {recommendation.get('summary') or '(use only the supplied titles; do not invent details)'}\n"
            f"Verified URL for the pinned comment: {recommendation['url']}\n"
        )
    if fandom_episode:
        prompt=("Write a varied, warm and friendly spoken outro for this CreepyPasta story episode. "
                "Do not call it a Reddit post, name an author who is not supplied, or ask viewers to follow/upvote anyone. "
                "The exact source and Creative Commons credit will be added separately after your spoken text. "
                "Thank the audience, ask them to like, comment what they thought, and subscribe for more. "
                + recommendation_instruction + "Keep concise and friendly. Do not invent facts. Return only spoken text.")
    else:
        prompt=("Write a varied, warm and friendly spoken outro for this episode of "+kind+". The spoken words may carry any fitting emotion, but voice delivery remains warm and friendly. "
                "Thank the audience, ask them to like, comment what they thought, and subscribe for more. "
                + ("For this confessions episode, naturally invite viewers to share a confession of their own; vary the wording and explicitly say they can submit it to Split Node. " if confession else "")
                + recommendation_instruction +
                "Shout out these writers; the final script will append a verified one-time credit line, so do not list usernames yourself: "+author_names+". "
                +("Make this a little longer (around 100-140 words), compassionate toward vulnerable people, nuanced about moral dilemmas, disapproving of deliberate harm, and include a gentle self-care note. Do not ask viewers to follow/upvote confession authors." if confession else "Keep concise and friendly; invite support for the writers on Reddit.")
                +"Do not invent facts. Return only spoken text.")
    text=_clean(local_llm(prompt,temperature=0.75))
    # Retain LLM-authored copy, but remove any model-generated author names or confession promo asks;
    # the verified credit/support line is appended once below.
    sentences=[s.strip() for s in text.replace('!','.').replace('?','.').split('.') if s.strip()]
    kept=[]
    for sentence in sentences:
        tokens=set(re.findall(r"[A-Za-z0-9_]+",sentence.casefold()))
        if any(re.search(rf"(?<![A-Za-z0-9_-]){re.escape(a)}(?![A-Za-z0-9_-])", sentence, re.I)
               for a in authors):
            continue
        if confession and ("follow" in tokens or "upvote" in tokens or "upvoting" in tokens): continue
        kept.append(sentence)
    text=_clean(". ".join(kept)).rstrip(" ,.;")
    if not all(x in text.casefold() for x in ("like","comment","subscribe")):
        text=(text+" Please like the video, comment what you thought about these stories, and subscribe for more.").strip()
    text+=" If you'd like to support our work, please check the pinned comment!"
    if confession and not ("confession" in text.casefold() and ("submit" in text.casefold() or "share" in text.casefold())):
        text += " " + _confession_cta(stories, "spoken")
    if confession and len(text.split())<70:
        text=(text+" Some of these confessions describe experiences that are hard to carry alone. If a story touched something personal, pause, reach out to someone you trust, and give yourself space. We can hold more than one truth at once: people deserve compassion, and harmful choices still matter. Thank you for listening with care.").strip()
    if authors: text+=f" A special shoutout to {author_names}."
    if fandom_episode:
        text += " The story text is reproduced verbatim from the CreepyPasta Wiki under the Creative Commons license shown on its source page. The source and license details are in the description."
    elif not confession and ("follow" not in text.casefold() or "upvot" not in text.casefold()):
        text+=" Please support them on Reddit by following and upvoting their stories."
    if recommendation and recommendation.get("title") and recommendation["title"].casefold() not in text.casefold():
        text += f" If you want another similar story, watch {recommendation['title']}, linked in the pinned comment."
    final_tokens=re.findall(r"[A-Za-z0-9_]+",text.casefold())
    counts={a:len(re.findall(rf"(?<![A-Za-z0-9_-]){re.escape(a)}(?![A-Za-z0-9_-])", text, re.I))
            for a in authors}
    if any(v!=1 for v in counts.values()): raise RuntimeError(f"Outro author-credit verification failed: {counts}")
    if not all(x in text.casefold() for x in ("like","comment","subscribe")): raise RuntimeError("Outro missing requested audience CTA")
    if not fandom_episode and not confession and ("follow" not in text.casefold() or "upvot" not in text.casefold()): raise RuntimeError("Regular-story outro missing Reddit support request")
    return text


def _build_outro_legacy(stories: list[dict], extended_personal: bool = False, confession: bool = False) -> str:
    authors=list(dict.fromkeys(str(s.get("author") or "").strip() for s in stories if str(s.get("author") or "").strip()))
    author_names=", ".join("u/"+a for a in authors) or "the writers who shared these posts"
    prompt=("Write a warm, friendly spoken outro for this Reddit episode. Vary each episode's wording. Voice delivery stays warm and friendly; words may be dark or solemn. Ask listeners to like, comment, subscribe, and thank them. Shout out every author exactly once and ask viewers to support them on Reddit by following and upvoting. Authors: "+author_names+". "+("For a disturbing-confessions episode, make it longer, especially compassionate to vulnerable people, encourage self-care, and do not excuse deliberate harm. " if confession else "Keep friendly. ")+"Return only spoken text.")
    text=_clean(local_llm(prompt,temperature=0.75))
    if len(text)<60 or "subscribe" not in text.casefold() or "like" not in text.casefold():
        text="Thank you for being here. Please like, comment what you thought, and subscribe for more. A shoutout to "+author_names+". Support them on Reddit by following and upvoting their original posts."
    text+=" If you'd like to support our work, please check the pinned comment!"
    return text


def build_description_body(ep: Path, stories: list[dict], source_mode: str) -> str:
    """Write the episode's YouTube blurb.

    This is the only part of the packaging that has to be written per episode,
    so it is generated here and stored in description_meta.json. Later stages
    only rebuild the mechanical sections (sources, chapters, tags, channels).
    """
    if source_mode == ORIGINAL_SOURCE_MODE:
        return (
            "The reader sits down in The Reader's Den thinking the stories are only words on a screen. Then the room answers back. "
            "A late-night horror about the uneasy distance between the person reading and the thing being read.\n\n"
            "ORIGINAL STORY\n"
            "This story was written by Split Node from an original story supplied by Ads_Doctor_Melbourne. "
            "It is original fiction. The r/nosleep label on the text cards is for visual presentation only and does not indicate Reddit publication.\n"
            "Copyright © 2026 DrGekoz / Split Node. All rights reserved.\n\n"
            "Subscribe for more original horror from Split Node.\n"
            "#originalstory #horrorstories #nosleepinspired #splitnode"
        )
    if _is_fandom_episode(stories):
        sources = []
        for story in stories:
            title = _clean(story.get("title"))
            url = str(story.get("source_url") or "").strip()
            sources.append(f"- {title}\n  Source: {url}")
        source_lines = "\n".join(sources)
        return (
            "A U.S. Forest Service search-and-rescue officer recounts unsettling cases from the wilderness. "
            "The story is narrated verbatim, with the original story wording preserved.\n\n"
            "CREATIVE COMMONS SOURCE CREDIT\n"
            f"{source_lines}\n"
            "The source page is Creative Commons licensed; see its page for the applicable license terms. "
            "The captured source metadata does not identify a separate original-author byline. "
            "Wiki markup was removed for narration; the story wording itself was not rewritten.\n\n"
            "Subscribe for more horror stories from Split Node.\n"
            "#creepypasta #horrorstories #splitnode"
        )
    override = ep / "body_override.txt"
    if override.is_file():
        return override.read_text(encoding="utf-8").strip()
    listed = "\n".join(
        f"- {s['title']} by u/{s['author']} in r/{s['subreddit']}" for s in stories
    )
    if source_mode == ORIGINAL_SOURCE_MODE:
        prompt = (
            "Write the opening blurb for a YouTube horror narration video containing one original story written by Split Node, from user-supplied source material. "
            "This is r/nosleep-inspired in tone only. Never claim it is on Reddit, submitted to Reddit, an actual Reddit post, or a Reddit account's work. "
            "Describe only details supported by the actual story text and title. Do not invent plot points, characters, or endings. "
            "Do not use em dashes, links, or false source claims. Return only the blurb text.\n\n"
            f"Story material: {final_story_material(ep, stories)}"
        )
    else:
        prompt = (
            "Write the opening blurb for a YouTube horror narration video. Two short "
            "paragraphs, maximum 55 words total. The stories are REAL Reddit posts, so "
            "never claim they are fiction, and never claim the events did not happen. "
            "Describe what the viewer is about to hear in a compelling way, using only "
            "the details in the titles. Do NOT invent plot points, characters or endings "
            "Do not use em dashes. Do not mention credit or links. "
            "Do not include analysis, planning, or step-by-step reasoning. "
            "Return only the blurb text.\n\n"
            f"Stories in this episode, in order:\n{listed}"
        )
    blurb = _strip_reasoning(_clean(local_llm(prompt, temperature=0.8)))
    if len(blurb.split()) > 90:
        blurb = ""
    if not blurb:
        blurb = ("An original horror story written for Split Node." if source_mode == ORIGINAL_SOURCE_MODE
                 else "Tonight: real Reddit horror stories, narrated word for word.")
    if source_mode == ORIGINAL_SOURCE_MODE:
        year = __import__("datetime").datetime.now().year
        credit = (
            "ORIGINAL STORY\n"
            "This original horror story was written by Split Node. It is channel-original fiction, "
            "not a Reddit post, and has no Reddit source link. "
            f"Copyright © {year} DrGekoz / Split Node. All rights reserved. "
            "No reproduction, redistribution, or adaptation without prior written permission."
        )
        subscribe = "Subscribe for more original horror stories from Split Node."
        hashtags = "#originalstory #horrorstories #nosleepinspired #splitnode"
    else:
        credit = (
            "These are the original Reddit posts, narrated word for word, with every "
            "author credited and the selected comments quoted exactly as they were written."
            if source_mode == "linked-real"
            else "Every story in this episode was written for this channel."
        )
        subscribe = (_confession_cta(stories, "description")
                    if _is_confessions_episode_dir(ep)
                    else "Subscribe for more narrated Reddit horror stories.")
        hashtags = "#redditstories #horrorstories #creepypasta #nosleep #scarystories"
    rights_notice = "All music and sound effects are produced by me and may not be used in other productions without express permission."
    return f"{blurb}\n\n{credit}\n\n{rights_notice}\n\n{subscribe}\n\n{hashtags}"


def _scaffold_description_meta(ep: Path, meta: dict, source_mode: str,
                              stories: list[dict]) -> dict:
    """Make sure description_meta.json is complete before publishing.

    `make_episode_title.py` merges into this file, so without the scaffolding the
    only keys present are the title ones and the description comes out with no
    body at all.
    """
    meta = dict(meta or {})
    meta.setdefault("episode", _episode_number(ep))
    meta.setdefault("label", " / ".join(s["title"] for s in stories[:1]) or ep.name)
    meta["source_mode"] = meta.get("source_mode") or source_mode
    if _is_fandom_episode(stories):
        meta["episode_kind"] = "creepypasta_fandom_wiki"
        (ep / "episode_kind.json").write_text(
            json.dumps({"kind": "creepypasta_fandom_wiki"}, indent=2), encoding="utf-8")
        meta["body"] = build_description_body(ep, stories, source_mode)
    kind_path = ep / "episode_kind.json"
    if kind_path.is_file():
        try:
            kind_data = json.loads(kind_path.read_text(encoding="utf-8"))
            meta["episode_kind"] = kind_data.get("kind") or meta.get("episode_kind")
        except (OSError, ValueError):
            pass
    if ep.name=="episode_061" and (ep/"description.txt").exists():
        desc=(ep/"description.txt").read_text(encoding="utf-8")
        meta["description"]=desc
        meta["body"]=desc.split("\n\nORIGINAL STORY\n",1)[0]
        meta["title"]="The Reader's Den | Original Story by Split Node"
        meta["final_story_title"]="The Reader's Den"
        meta["source_mode"]=ORIGINAL_SOURCE_MODE
        meta["story_provenance"]="original fiction; supplied text credited to Ads_Doctor_Melbourne"
    if not str(meta.get("body") or "").strip() or "confession" in str(meta.get("episode_kind") or "").casefold():
        meta["body"] = build_description_body(ep, stories, meta["source_mode"])
    for key, default in (("sources", []), ("tags", []), ("chapters", []),
                         ("youtube_playlist", "")):
        meta.setdefault(key, default)
    if source_mode==ORIGINAL_SOURCE_MODE:
        meta["synthetic_display_subreddit"]=""
        meta["synthetic_reddit_presentation"]=False
        meta["tags"]=[t for t in meta.get("tags",[]) if not any(w in str(t).casefold() for w in ("reddit","nosleep","subreddit","creepypasta","true scary","real horror","archive stories","deleted posts"))]
    (ep / "description_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return meta


def _episode_number(ep: Path) -> int:
    digits = "".join(c for c in ep.name if c.isdigit())
    return int(digits) if digits else 0


def _packaging_fingerprint(stories: list[dict], source_mode: str,
                           options: dict) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps({
        "packaging_version": 5, "source_mode": source_mode,
        "confession": bool(options.get("confession")),
        "subscriber_goal": int(options.get("subscriber_goal") or 0),
        "goal_timeframe": str(options.get("goal_timeframe") or ""),
        "current_subscriber_count": int(options.get("current_subscriber_count") or 0),
        "subscriber_count_source": str(options.get("subscriber_count_source") or ""),
        "extended_outro": bool(options.get("extended_outro")),
        "episode_seconds": float(options.get("episode_seconds") or 0),
        "theme": str(options.get("theme") or ""),
    }, sort_keys=True).encode("utf-8"))
    for story in stories:
        path = Path(str(story.get("file") or ""))
        digest.update(str(story.get("title") or "").encode("utf-8"))
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--source-mode", default="")
    ap.add_argument("--extended-outro", action="store_true")
    ap.add_argument("--confession", action="store_true", help="compassionate disturbing-confessions episode packaging")
    ap.add_argument("--episode-seconds", type=float, default=0.0,
                    help="stated episode runtime in seconds; 0 = derive from the measured narration")
    ap.add_argument("--subscriber-goal", type=int, default=SPLIT_NODE_SUBSCRIBER_GOAL)
    ap.add_argument("--goal-timeframe", default=SPLIT_NODE_SUBSCRIBER_DEADLINE)
    ap.add_argument("--resume", action="store_true", help="resume existing episode artifacts without re-running completed source preparation")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    meta_path = ep / "description_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    source_mode = args.source_mode or str(meta.get("source_mode") or "linked-real")

    stories = load_stories(ep)
    if not stories:
        raise SystemExit("no story JSON or transcripts found to package")

    narrative_path = ep / "narrative_config.json"
    titles_path = ep / "titles.json"
    # A failed/retried package stage must reuse completed packaging artifacts.
    # Do this before subscriber API/LLM work so a late-stage retry doesn't redo
    # summaries/comment-selection-adjacent packaging unnecessarily.
    if args.resume and not args.force and narrative_path.exists() and titles_path.exists():
        try:
            prior = json.loads(narrative_path.read_text(encoding="utf-8"))
        except Exception:
            prior = {}
        summary_cache_path = ep / "transition_summaries.json"
        try:
            summary_cache = json.loads(summary_cache_path.read_text(encoding="utf-8"))
        except Exception:
            summary_cache = []
        expected_stories = load_stories(ep)
        summary_cache_valid = (
            isinstance(summary_cache, list)
            and len(summary_cache) == len(expected_stories)
            and all(_transition_is_usable(str(item)) for item in summary_cache)
        )
        transitions = prior.get("transitions")
        transitions_valid = (isinstance(transitions, list)
                             and not any(_transition_prompt_leak(str(item)) for item in transitions))
        if (prior.get("intro") and prior.get("outro")
                and transitions_valid and summary_cache_valid):
            _scaffold_description_meta(ep, meta, source_mode, stories)
            print(json.dumps({"status": "kept", "stories": len(stories), "reason": "resume-existing-narrative"}, indent=2))
            return 0
    warning_path = ep / "warning_transcript.txt"
    warning_path.unlink(missing_ok=True)
    (ep/"warning.txt").unlink(missing_ok=True)

    # During an explicit resume, retain verified package source material and
    # use the most recently persisted live subscriber snapshot when OAuth is
    # temporarily unavailable. Publishing still performs its independent
    # authenticated upload checks; this only avoids discarding narrative work.
    if args.resume and (ep / "youtube_subscriber_snapshot.json").is_file():
        try:
            cached_snapshot = json.loads((ep / "youtube_subscriber_snapshot.json").read_text(encoding="utf-8"))
            if cached_snapshot.get("channel_id") == "UCDDfP6EniEaIb3vJRRaUIEg" and int(cached_snapshot.get("subscriber_count", -1)) >= 0:
                subscriber_snapshot = cached_snapshot
            else:
                subscriber_snapshot = None
        except Exception:
            subscriber_snapshot = None
    else:
        subscriber_snapshot = None

    if args.resume and not args.force and titles_path.exists() and (ep / "transition_summaries.json").is_file():
        try:
            cached_titles=json.loads(titles_path.read_text(encoding="utf-8")).get("titles",[])
            cached_summaries=json.loads((ep/"transition_summaries.json").read_text(encoding="utf-8"))
        except Exception:
            cached_titles,cached_summaries=[],[]
        if (cached_titles==[s["title"] for s in stories] and isinstance(cached_summaries,list)
                and len(cached_summaries)==len(stories)
                and all(_transition_is_usable(str(x)) for x in cached_summaries)):
            from youtube_subscriber_count import fetch_split_node_subscribers
            snapshot=fetch_split_node_subscribers();count=int(snapshot["subscriber_count"])
            intro=_build_resume_safe_intro(stories,count,args.confession)
            recommendation=_published_recommendation(ep,stories,cached_summaries)
            config={"voice":"F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav",
                    "content_mode":"disturbing_confessions" if args.confession else ("creepypasta_fandom_wiki" if _is_fandom_episode(stories) else "reddit_stories"),
                    "source_mode":source_mode,"cold_open":"","existing_intro":intro,
                    "opening_order":["existing_full_intro"],"intro":intro,
                    "youtube_subscriber_snapshot":snapshot,
                    "outro":build_outro(stories,extended_personal=args.extended_outro,confession=args.confession,source_mode=source_mode,story_summaries=cached_summaries,episode_dir=ep,recommendation=recommendation),
                    "source_fingerprint":"resume-recovered","author_shoutouts":build_episode_author_manifest(stories),
                    "transitions":build_transitions(stories,cached_summaries,confession=args.confession),
                    "recommendation_status":"selected_published_story" if recommendation else "omitted_no_eligible_published_story",
                    "recommendation":recommendation or {}}
            narrative_path.write_text(json.dumps(config,indent=2,ensure_ascii=False),encoding="utf-8")
            _scaffold_description_meta(ep,meta,source_mode,stories)
            return 0

    # On explicit resume with no complete narrative artifact, reuse prior package
    # outputs where available rather than repeating existing Gemma work.
    existing_summary_path = ep / "transition_summaries.json"
    existing_summaries = None
    if args.resume and existing_summary_path.is_file():
        try:
            candidate = json.loads(existing_summary_path.read_text(encoding="utf-8"))
            if isinstance(candidate, list) and len(candidate) == len(stories) and all(str(x).strip() for x in candidate):
                existing_summaries = candidate
        except Exception:
            pass

    # Every new packaging pass makes a live authenticated YouTube Data API v3
    # request; stale cached/public-page counts are not accepted for narration.
    if subscriber_snapshot is None:
        from youtube_subscriber_count import fetch_split_node_subscribers
        subscriber_snapshot = fetch_split_node_subscribers()
        (ep / "youtube_subscriber_snapshot.json").write_text(json.dumps(subscriber_snapshot, indent=2), encoding="utf-8")
    current_subscriber_count = int(subscriber_snapshot["subscriber_count"])
    subscriber_goal = SPLIT_NODE_SUBSCRIBER_GOAL
    goal_timeframe = SPLIT_NODE_SUBSCRIBER_DEADLINE

    narrative_path = ep / "narrative_config.json"
    titles_path = ep / "titles.json"
    source_fingerprint = _packaging_fingerprint(stories, source_mode, {
        "confession": args.confession, "subscriber_goal": subscriber_goal,
        "goal_timeframe": goal_timeframe,
        "current_subscriber_count": current_subscriber_count,
        "subscriber_count_source": subscriber_snapshot["source"],
        "extended_outro": args.extended_outro,
        "episode_seconds": args.episode_seconds,
        "theme": (getattr(args, "theme", "") or episode_theme_for(ep)),
        "growth_rules_version": 5,
    })
    if narrative_path.exists() and titles_path.exists() and not args.force:
        try:
            prior = json.loads(narrative_path.read_text(encoding="utf-8"))
        except Exception:
            prior = {}
        if prior.get("source_fingerprint") == source_fingerprint:
            _scaffold_description_meta(ep, meta, source_mode, stories)
            print(json.dumps({"status": "kept", "stories": len(stories)}, indent=2))
            return 0

    titles_path.write_text(
        json.dumps({"titles": [s["title"] for s in stories]}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    summaries = existing_summaries if existing_summaries is not None else [story_summary(ep, s) for s in stories]
    if len(summaries) != len(stories) or any(not _transition_is_usable(str(x)) for x in summaries):
        summaries = [story_summary(ep, s) for s in stories]
    if len(summaries) != len(stories) or any(not _transition_is_usable(str(x)) for x in summaries):
        raise RuntimeError("story summaries failed validation; refusing to package analysis or malformed output")
    (ep / "transition_summaries.json").write_text(
        json.dumps(summaries, indent=2, ensure_ascii=False), encoding="utf-8")

    story_seconds=sum(float(s.get("words",0))*60/150 for s in stories)
    # An episode's measured narration determines the stated runtime. An explicit
    # --episode-seconds (non-zero) still overrides it for legacy calls.
    episode_seconds=float(args.episode_seconds or 0)
    if episode_seconds<=0 and story_seconds>0: episode_seconds=story_seconds+240
    # The episode's THEME and the reality frame its intro must honour are recorded
    # here so the metadata, the checklist gate and a later resume all agree.
    _theme = (getattr(args, "theme", "") or episode_theme_for(getattr(args, "episode", None))
              or ("confessions_real" if args.confession else ""))
    _label = ""
    _frame = "real" if args.confession else "unknown"
    try:
        import video_types as _VT
        if not args.confession and _theme:
            _spec = _VT.intro_for(_theme)
            _label = str(_spec.get("type_label") or "")
            _frame = str(_spec.get("reality_frame") or "unknown")
    except Exception:  # noqa: BLE001
        pass
    if source_mode == ORIGINAL_SOURCE_MODE:
        _label = "Original Story by Split Node"
        _frame = "fictional"
    if source_mode == ORIGINAL_SOURCE_MODE:
        cold_open = ""
        intro_text = build_original_intro(ep/"story_01_transcript.txt", meta.get("synthetic_display_author","Ads_Doctor_Melbourne"), current_subscribers=current_subscriber_count)
        build_intro.last_cues = {"version": 3, "subscriber_count": current_subscriber_count,
                                 "subscriber_goal": subscriber_goal,
                                 "subscriber_deadline": goal_timeframe,
                                 "subscriber_count_source": subscriber_snapshot["source"],
                                 "subscriber_cta": _subscriber_goal_cta(current_subscriber_count)}
    else:
        intro_text = build_intro(stories, source_mode, episode_seconds=episode_seconds, confession=args.confession,
                                 subscriber_goal=subscriber_goal, goal_timeframe=goal_timeframe,
                                 current_subscriber_count=current_subscriber_count,
                                 theme=(getattr(args, "theme", "") or episode_theme_for(getattr(args, "episode", None))),
                                 story_summaries=summaries,
                                 story_notes="\n".join(str(s.get("notes") or "") for s in stories if s.get("notes")))
        cold_open = ""
    if source_mode == ORIGINAL_SOURCE_MODE:
        intro_text = re.sub(r"\\bthese tales\\b", "this story", intro_text, flags=re.I)
        intro_text = re.sub(r"\\bwe had\\b", "we have", intro_text, count=1, flags=re.I)
    existing_intro = intro_text
    # The episode opens with the complete greeting-led intro; there is no separate hook.
    recommendation = _published_recommendation(ep, stories, summaries)
    config = {
        "voice": "F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav",
        "video_type": _theme,
        "video_type_label": _label,
        "intro_reality_frame": _frame,
        "content_mode": "original_drgekoz" if source_mode == ORIGINAL_SOURCE_MODE else ("disturbing_confessions" if args.confession else ("creepypasta_fandom_wiki" if _theme == "creepypasta_fandom_wiki" else "reddit_stories")),
        "source_mode": source_mode,
        "growth_rules_version": 5,
        "title_thumbnail_rule": "Title-derived phrase from the final story title; no story-quote hook is requested from the LLM. Thumbnail art adds one clear high-contrast visual clue.",
        "cold_open": "",
        "existing_intro": existing_intro,
        "opening_order": ["existing_full_intro"],
        "intro": intro_text,
        "intro_keyword_cues": build_intro.last_cues,
        "subscriber_goal": subscriber_goal,
        "subscriber_deadline": goal_timeframe,
        "youtube_subscriber_snapshot": subscriber_snapshot,
        "recommendation_status": "selected_published_story" if recommendation else "omitted_no_eligible_published_story",
        "recommendation": recommendation or {},
        "outro": build_outro(stories, extended_personal=args.extended_outro, confession=args.confession, source_mode=source_mode, story_summaries=summaries, episode_dir=ep, recommendation=recommendation),
        "source_fingerprint": source_fingerprint,
        "author_shoutouts": build_episode_author_manifest(stories),
        "transitions": build_transitions(stories, summaries, confession=args.confession),
    }
    if source_mode == ORIGINAL_SOURCE_MODE:
        config["outro"] = re.sub(r"\\b(?:two|2) original stories?\\b", "one original story", config["outro"], count=1, flags=re.I)
        config["outro"] = re.sub(r"\\bthese tales\\b", "this story", config["outro"], flags=re.I)
        config["outro"] = re.sub(r"\\bwe had\\b", "we heard", config["outro"], count=1, flags=re.I)
    meta["growth_packaging"] = {
        "version": 2,
        "title_thumbnail_rule": config["title_thumbnail_rule"],
        "cold_open": cold_open,
        "existing_intro": existing_intro,
        "opening_order": config["opening_order"],
        "subscriber_count": current_subscriber_count,
        "subscriber_count_source": subscriber_snapshot["source"],
        "subscriber_count_queried_at_utc": subscriber_snapshot["queried_at_utc"],
        "subscriber_goal": subscriber_goal,
        "subscriber_deadline": goal_timeframe,
        "recommendation_status": config["recommendation_status"],
        "recommendation": recommendation or {},
    }
    narrative_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    _scaffold_description_meta(ep, meta, source_mode, stories)
    print(json.dumps({
        "episode": str(ep), "source_mode": source_mode, "stories": len(stories),
        "titles": [s["title"] for s in stories],
        "intro": config["intro"],
        "transitions": len(config["transitions"]), "outro_chars": len(config["outro"]),
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

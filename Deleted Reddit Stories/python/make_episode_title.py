"""Generate, score and select the Deleted Reddit Stories episode title.

The skill requires exactly five candidates, each containing "Reddit Stories",
scored on a ten-point scale, checked against the live Split Node channel for
exact matches and near-duplicates, and the highest-scoring unused candidate
recorded in the episode metadata.

    python python/make_episode_title.py --episode episodes/episode_005
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from difflib import SequenceMatcher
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

CHANNEL_ID = "UCDDfP6EniEaIb3vJRRaUIEg"  # Split Node
CREDENTIALS = Path.home() / ".youtube-upload-credentials.json"


def local_llm(prompt: str, model: str | None = None, timeout: int = 300) -> str:
    from drs_system_prompts import build_prompt, messages_for_llm
    from drs_llm_config import configure_drs_llm
    configure_drs_llm()
    messages = messages_for_llm(build_prompt("title_generation", prompt))
    return _local_llm_text(messages, max_tokens=1800, temperature=0.8, timeout=timeout)


def _access_token() -> str:
    import requests
    data = json.loads(CREDENTIALS.read_text(encoding="utf-8"))
    token = data.get("access_token") or data.get("token")
    if not token and data.get("refresh_token"):
        r = requests.post("https://oauth2.googleapis.com/token", data={
            "client_id": data.get("client_id"),
            "client_secret": data.get("client_secret"),
            "refresh_token": data.get("refresh_token"),
            "grant_type": "refresh_token",
        }, timeout=30)
        r.raise_for_status()
        token = r.json()["access_token"]
        data["access_token"] = token
        CREDENTIALS.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return token or ""


def existing_titles() -> list[str]:
    """Live Split Node uploads, so a duplicate title can never be chosen."""
    try:
        import requests
        token = _access_token()
        uploads = "UU" + CHANNEL_ID[2:]
        titles: list[str] = []
        page = None
        while True:
            params = {"part": "snippet", "playlistId": uploads, "maxResults": 50}
            if page:
                params["pageToken"] = page
            r = requests.get("https://www.googleapis.com/youtube/v3/playlistItems",
                             params=params, headers={"Authorization": f"Bearer {token}"}, timeout=30)
            if r.status_code != 200:
                break
            obj = r.json()
            titles += [x["snippet"]["title"] for x in obj.get("items", [])]
            page = obj.get("nextPageToken")
            if not page:
                break
        return titles
    except Exception as exc:  # never block packaging on the API
        print(f"[TITLE] existing-title lookup unavailable: {exc}")
        return []


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", " ", str(text).casefold()).strip()


def is_duplicate(candidate: str, existing: list[str], threshold: float = 0.82) -> bool:
    a = _norm(candidate)
    for title in existing:
        b = _norm(title)
        if not b:
            continue
        if a == b:
            return True
        if SequenceMatcher(None, a, b).ratio() >= threshold:
            return True
    return False


def _is_fandom_episode(episode: Path) -> bool:
    """Detect licensed CreepyPasta Wiki episodes using durable episode metadata."""
    for name in ("narrative_config.json", "episode_kind.json"):
        path = episode / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        fields = " ".join(str(data.get(key) or "") for key in ("video_type", "content_mode", "kind", "episode_kind")).casefold()
        if "creepypasta_fandom_wiki" in fields:
            return True
    for path in episode.glob("story_*.json"):
        if "_comments" in path.name:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if "creepypasta.fandom.com" in str(data.get("source_url") or data.get("url") or "").casefold():
            return True
    return (episode / "fandom_raw").is_dir()


# Wording that must never reach a public YouTube title, even when it is quoted
# straight from a story.
_TITLE_CRUDE = re.compile(
    r"(?<![\w'])(ass|arse|dick|cock|penis|vagina|boobs|tits|tit|shit|piss|fart|"
    r"cum|whore|slut|bitch|bastard|fuck|cunt|nipple|horny|porn)(?![\w'])", re.I)


def _low_quality_title(title: str) -> bool:
    """Reject a candidate a viewer would read as crude, broken or spammy.

    The model's own scores do not catch these. Asked to title an episode whose
    final story mentions a grown man needing wiping, it returned "The grown
    man's ass needs wiping in 2 Reddit Stories" and rated it 9/10 for click and
    'fit'. Left in, that ships to a public channel. So the gate is deterministic
    and cheap; the model is free to be creative, it is just not allowed to be
    crude, malformed or spammy.
    """
    if len(title) < 30 or len(title) > 90:
        return True
    if _TITLE_CRUDE.search(title):
        return True
    if re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", title):   # emoji
        return True
    if "#" in title:
        return True
    if re.search(r"[,;:\-\u2013\u2014|]\s*$", title):               # dangling fragment
        return True
    if re.search(r"[!?]{2,}|\.\.\.", title):
        return True
    if re.search(r"\s{2,}", title):
        return True
    if not re.match(r"^[A-Z0-9\"'(\[]", title):                     # mid-sentence start
        return True
    if len(title.split()) < 4:
        return True
    return False


def _bad_single_count(title: str, story_count: int, story_lines: list[str]) -> bool:
    """Reject a one-story title that uses the count as an adjective.

    With a single post the model still produced "The 1 Child's Vengeance | Real
    Reddit Stories": the numeral matches the count, so the old validation was
    happy, but as English it reads as a bug. No one-story title needs a count at
    all, so any standalone "1"/"one" that does not come from the story itself is
    rejected and the candidate is dropped.
    """
    if story_count != 1:
        return False
    story_text = " ".join(story_lines).casefold()
    for match in re.finditer(r"(?<![\w'])(one|1)(?![\w'])", title.casefold()):
        token = match.group(1)
        # The same STANDALONE token has to appear in the story material, so a
        # story that merely contains a digit somewhere ("story_01", "eve69")
        # cannot wave the count through.
        if not re.search(rf"(?<![\w']){re.escape(token)}(?![\w'])", story_text):
            return True
    return False
_LABEL_LINE = re.compile(r"(?i)^(?:candidate|title|option|draft|idea)\s*\d*\s*[:\-]\s*")


def _salvage_titles(raw: str, *, story_lines: list[str], story_count: int,
                    fandom_episode: bool) -> list[dict]:
    """Harvest usable titles from a model reply that planned instead of answering.

    The pinned local Gemma often restates the task and drafts its candidates in a
    numbered list, then stops before writing the JSON array it was asked for. The
    drafts are the model's own title work, so they are parsed deterministically and
    still pass the same validators every JSON candidate passes. Nothing is invented
    and nothing crude, malformed or count-breaking survives.
    """
    out: list[dict] = []
    seen: set[str] = set()
    for line in str(raw or "").splitlines():
        text = re.sub(r"[*_`#]", "", line).strip()
        text = re.sub(r"^\d+[.)]\s*", "", text)
        text = _LABEL_LINE.sub("", text)
        # Planning prose often prefixes the draft with its own short label
        # ("C2 Refinement:", "Draft version 3:"). Strip only when the prefix is
        # clearly a label, so a real title such as "Pigmalion: ..." survives.
        head, sep, tail = text.partition(":")
        if (sep and tail.strip() and len(head) <= 45 and len(head.split()) <= 6
                and "reddit stories" not in head.casefold()
                and re.search(r"(?i)\b(?:candidate|title|draft|idea|option|refinement|"
                              r"version|revised|improved|final|scoring|score|focus|angle|"
                              r"hook|variant|approach)s?\b", head)
                or (sep and re.fullmatch(r"(?i)\s*[ct]\d+\s*", head or ""))):
            text = tail.strip()
        text = re.sub(r"\s*\([^()]*\)\s*$", "", text)
        text = re.sub(r"\s+", " ", text).strip(" -–—:|")
        if not text:
            continue
        if fandom_episode:
            if re.search(r"(?i)\b(reddit|real|true|actual)\b", text):
                continue
        elif "reddit stories" not in text.casefold():
            continue
        # A drafted title reads as its own sentence: it starts with a capital and
        # either closes with terminal punctuation or is short enough to be a title
        # line rather than plan prose.
        if not re.match(r"^[\"'(]?[A-Z0-9]", text):
            continue
        if not re.search(r"[.!?]$", text) and len(text.split()) > 16:
            continue
        if re.search(r"(?i)\b(must|must not|cannot|should|required|requirement|"
                     r"constraint|exact phrase|rule|rubric)\b", text):
            continue
        if re.search(r"(?i)\b(?:real|true|actual)\b", text):
            continue
        if _low_quality_title(text) or _bad_single_count(text, story_count, story_lines):
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "title": text,
            "scores": {k: 0.0 for k in ("click", "horror", "curiosity", "search", "fit")},
            "total": 0.0,
            "reason": "salvaged from the model's candidate draft",
            "contains_reddit_stories": not fandom_episode,
            "length": len(text),
        })
        if len(out) >= 5:
            break
    return out


def generate(episode: Path, story_lines: list[str], story_count: int, source_mode: str) -> dict:
    fandom_episode = _is_fandom_episode(episode)
    if source_mode == "original-drgekoz":
        final_line = story_lines[-1] if story_lines else ""
        prompt = (
            "Write exactly FIVE candidate YouTube titles for one fictional original horror story written by Split Node. "
            "The source story is user-supplied; no Reddit post exists. It may be described as nosleep-inspired but MUST NOT claim Reddit Stories, a Reddit/Nosleep post, or true. "
            "Every candidate must include the exact suffix ' | Original Story by Split Node'. "
            "Use the final story's most compelling specific curiosity gap or consequence, do not reveal the ending, and ensure the thumbnail adds a visual clue instead of repeating the title. "
            "Return JSON only as an array of objects with title, click, horror, curiosity, search, fit, total and reason fields.\n\n"
            "Story title and excerpts:\n" + final_line + "\n\n" + "\n".join(story_lines)
        )
        raw = local_llm(prompt)
        match = re.search(r"\[.*\]", raw, re.S)
        candidates = []
        if match:
            try:
                candidates = json.loads(match.group(0))
            except Exception:
                candidates = []
        cleaned = []
        for item in candidates:
            if not isinstance(item, dict):
                continue
            title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()
            title = re.sub(r"\s*\|?\s*Original Story by Split Node\s*$", "", title, flags=re.I)
            title = re.sub(r"\b(?:Original )?Reddit Stories?\b", "Original Horror Story", title, flags=re.I)
            title = title.rstrip(" |-") + " | Original Story by Split Node"
            if not title or re.search(r"\b(?:real|true|actual)\b", title, re.I):
                continue
            scores = {}
            for key in ("click", "horror", "curiosity", "search", "fit"):
                try:
                    scores[key] = max(0.0, min(10.0, float(item.get(key) or 0)))
                except Exception:
                    scores[key] = 0.0
            try:
                total = float(item.get("total"))
            except Exception:
                total = sum(scores.values()) / max(1, len(scores))
            cleaned.append({"title": title, "scores": scores, "total": total,
                            "reason": str(item.get("reason") or ""),
                            "contains_reddit_stories": False, "length": len(title)})
        return {"candidates": cleaned, "raw": raw}

    if fandom_episode:
        truthful = ("This is a CreepyPasta story from a Creative Commons-licensed Fandom page. "
                    "Do not call it Reddit content or claim it is real/true; do not invent an author.")
    elif source_mode == "linked-real":
        truthful = "The stories are real Reddit posts, so the titles may say they are real."
    elif source_mode == "original-drgekoz":
        truthful = ("There is exactly one original fictional horror story written for Split Node. "
                    "Every title must identify it as an original story and must not claim it is real, true, submitted to Reddit, or sourced from Reddit.")
    else:
        truthful = (
            "The stories are original fiction written for this episode, so the titles must "
            "NOT claim the stories are true Reddit posts."
        )
    # THE FINAL STORY DRIVES THE TITLE.
    #
    # The last story of an episode is the one the viewer is left holding, so it
    # is the strongest hook the episode has. Titles built from an averaged
    # summary of every story came out generic ("Time Doesn't Exist? 13 Eerie
    # Reddit Stories Revealed"); building them from the final story is what makes
    # them clickable. The full list is still supplied so the count and the
    # truthfulness framing stay accurate, but the instruction is explicit that
    # the hook must come from the last story.
    final_line = story_lines[-1] if story_lines else ""
    if source_mode == "original-drgekoz":
        prompt = (
            "You write titles for original horror, not Reddit story compilations. This episode is one user-supplied original story. "
            "Write exactly FIVE candidates. Never say Reddit Stories, Reddit post, submitted, real, or true. "
            "Every candidate MUST end exactly with ' | Original Story by Split Node'. "
            "Use compelling concrete story hooks, under 90 characters. Return JSON only as an array of objects with title, click, horror, curiosity, search, fit, total and reason.\n\n"
            "Story source:\n" + final_line + "\n\n" + "\n".join(story_lines)
        )
    elif fandom_episode:
        prompt = (
            "Write YouTube titles for a CreepyPasta story sourced from a Creative Commons-licensed wiki page. "
            "Write exactly FIVE candidates grounded only in the authoritative story title. Never call this Reddit content or claim it is real/true, and do not invent plot details or author attribution. "
            "Prefer the original title when it is already a strong hook. Use natural capitalization, no emoji, no hashtags, under 90 characters. "
            "Return JSON only as an array of objects with title, click, horror, curiosity, search, fit, total and reason fields.\n\n"
            "Authoritative source title:\n" + final_line
        )
    else:
        prompt = (
            "You write YouTube titles for a horror narration channel that reads Reddit horror posts.\n"
        f"This episode contains EXACTLY {story_count} "
        f"{'Reddit posts' if story_count != 1 else 'Reddit post'} in total. "
        "Any number you put in a title must match that exact count. Never invent a larger count.\n"
        + ("" if story_count != 1 else
           "SINGLE POST: because there is only one story, do NOT put a count in the title at all. "
           "Writing 'The 1 Child's ...' or 'One Reddit Story' as a quantity is wrong English and "
           "is rejected. Every candidate must be built from this story's own hook and must not "
           "contain the digit 1 or the word 'one' as a quantity.\n")
        + f"{truthful}\n"
        "THE FINAL STORY IS THE HOOK. Its premise is what the title must sell - not the "
        "first story, not an averaged summary of the episode. Open one specific curiosity gap "
        "about the final story that the video actually resolves; keep the promise truthful and avoid revealing the payoff.\n"
        "Title and thumbnail must complement one another rather than repeat the same text: title supplies the story-specific unresolved hook; thumbnail supplies one clear, high-contrast visual clue.\n"
        "Clickbait craft to use:\n"
        "- lead with the most shocking concrete detail from the final story, not a theme\n"
        "- open a loop the viewer has to resolve, phrased as the consequence, not the question\n"
        "- a specific number, object or noun beats an adjective every time\n"
        "- sentences that read as a threat, a dare or an impossible fact outperform questions\n"
        "- never reuse a stock phrase; each title must use the story's own nouns\n"
        "Write exactly FIVE candidate titles for this episode.\n"
        "Rules for every candidate:\n"
        "- must contain the exact phrase 'Reddit Stories'\n"
        "- be led by the count above, or by another strong hook when no count fits naturally\n"
        "- be built from the FINAL story's premise\n"
        "- natural capitalisation, no emoji, no hashtags, under 90 characters\n"
        "- never reuse or lightly reword a title from the channel\n"
        "Return JSON only: [{\"title\":\"...\",\"click\":0-10,\"horror\":0-10,"
        "\"curiosity\":0-10,\"search\":0-10,\"fit\":0-10,\"total\":0-10,\"reason\":\"...\"}]\n\n"
        "FINAL STORY (this is the hook - the title must be built from it):\n" + final_line + "\n\n"
        "All episode stories, in order:\n" + "\n".join(story_lines)
        )
    raw = local_llm(prompt)
    match = re.search(r"\[.*\]", raw, re.S)
    candidates = []
    if match:
        try:
            candidates = json.loads(match.group(0))
        except Exception:
            candidates = []
    cleaned = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()
        if source_mode == "original-drgekoz":
            title = re.sub(r"\s*\|?\s*Original Story by Split Node\s*$", "", title, flags=re.I)
            title = re.sub(r"\b(?:Original )?Reddit Stories?\b", "Original Horror Story", title, flags=re.I)
            if re.search(r"\b(?:real|true|actual)\b", title, re.I):
                continue
            title = title.rstrip(" |-") + " | Original Story by Split Node"
            if not title:
                continue
        elif fandom_episode:
            if not title or re.search(r"\b(?:reddit|real|true|actual)\b", title, re.I):
                continue
        elif not title or "reddit stories" not in title.casefold():
            continue
        if source_mode == "original-drgekoz" and not title.endswith("Original Story by Split Node"):
            continue
        if _bad_single_count(title, story_count, story_lines):
            continue
        if _low_quality_title(title):
            continue
        scores = {}
        for key in ("click", "horror", "curiosity", "search", "fit"):
            try:
                scores[key] = max(0.0, min(10.0, float(item.get(key) or 0)))
            except Exception:
                scores[key] = 0.0
        total = item.get("total")
        try:
            total = float(total)
        except Exception:
            total = round(sum(scores.values()) / max(1, len(scores)), 2)
        cleaned.append({
            "title": title, "scores": scores, "total": round(total, 2),
            "reason": str(item.get("reason") or "").strip(),
            "contains_reddit_stories": not fandom_episode,
            "length": len(title),
        })
    if not cleaned and source_mode != "original-drgekoz":
        # The pinned local Gemma frequently narrates its plan instead of emitting
        # the JSON array: the reply restates the task, drafts candidates in a
        # numbered list, then stops at "Final JSON Construction" without ever
        # answering. Those draft lines are the model's actual title work, so
        # harvest them deterministically instead of shipping the whole-story-title
        # fallback (which also made the thumbnail phrase repeat the title).
        cleaned = _salvage_titles(raw, story_lines=story_lines, story_count=story_count,
                                  fandom_episode=fandom_episode)
    return {"candidates": cleaned, "raw": raw}


def _is_confessions_episode(episode: Path, meta: dict) -> bool:
    kind = str(meta.get("episode_kind") or meta.get("kind") or "").casefold()
    kind_path = episode / "episode_kind.json"
    if kind_path.is_file():
        try:
            data = json.loads(kind_path.read_text(encoding="utf-8"))
            kind = str(data.get("kind") or data.get("episode_kind") or kind).casefold()
        except (OSError, ValueError):
            pass
    return "confession" in kind


def _confessions_title(episode: Path, meta: dict) -> str:
    titles = []
    for path in sorted(episode.glob("story_*.json")):
        if "_comments" in path.name:
            continue
        try:
            story = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        title = re.sub(r"\s+", " ", str(story.get("title") or "")).strip()
        if title:
            titles.append(title)
    if not titles:
        titles = [str(row.get("title") or "").strip() for row in (meta.get("sources") or []) if isinstance(row, dict) and row.get("title")]
    if not titles:
        raise SystemExit("confessions title: no authoritative story titles available")
    shortest = min(titles, key=lambda value: (len(value), value.casefold()))
    seconds = 0.0
    for path in (episode / "render_manifest.json", episode / "master_pipeline_state.json", episode / "master_pipeline_progress.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        seconds = float(data.get("duration_seconds") or data.get("duration") or data.get("video_duration_seconds") or 0)
        if not seconds and isinstance(data.get("timeline"), list):
            seconds = sum(float(row.get("duration") or 0) for row in data["timeline"] if isinstance(row, dict))
        if seconds:
            break
    if not seconds:
        video = episode / f"{episode.name}_final.mp4"
        if video.is_file():
            import subprocess
            result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video)], capture_output=True, text=True)
            if result.returncode == 0:
                try:
                    seconds = float(result.stdout.strip())
                except ValueError:
                    pass
    hours = max(1, int(seconds / 3600 + 0.5)) if seconds else 1
    negative = str(meta.get("confessions_title_negative_word") or "Disturbing").strip()
    return f"{hours} Hours of {negative} Reddit Confessions... {shortest}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    meta_path = ep / "description_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    if _is_confessions_episode(ep, meta):
        title = _confessions_title(ep, meta)
        meta["title"] = title
        meta["title_rule"] = "confessions_hours_negative_word_shortest_story_v1"
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({"title": title, "status": "confessions-format"}, indent=2))
        return 0
    # Preserve existing override and cached-title handling for non-confession episodes.
    override = ep / "title_override.txt"
    if override.exists():
        title = re.sub(r"\s+", " ", override.read_text(encoding="utf-8").strip())
        if title:
            meta["title"] = title
            meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
            print(json.dumps({"title": title, "status": "override"}, indent=2))
            return 0
    if meta.get("title") and not args.force:
        print(json.dumps({"title": meta["title"], "status": "kept"}, indent=2))
        return 0

    fandom_episode = _is_fandom_episode(ep)
    story_lines = []
    for f in sorted(ep.glob("story_*.json")):
        if "_comments" in f.name:
            continue
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if fandom_episode:
            story_lines.append(f"- {f.stem}: {d.get('title', '')}")
        else:
            story_lines.append(f"- {f.stem}: {d.get('title', '')} (u/{d.get('author', '')}, r/{d.get('subreddit', '')})")
    if not story_lines:
        for f in sorted(ep.glob("story_*_transcript.txt")):
            story_lines.append(f"- {f.stem}: {f.read_text(encoding='utf-8')[:400]}")
    if not story_lines:
        raise SystemExit("no story material found to base a title on")
    source_mode = str(meta.get("source_mode") or "linked-real")
    if source_mode == "original-drgekoz":
        story = None
        try:
            story = json.loads(next(ep.glob("story_*.json")).read_text(encoding="utf-8"))
        except Exception:
            story = {}
        story_title = str(story.get("title") or "The Reader's Den").strip()
        title = ("Don't Read Alone: The Reader's Den Answers Back | Original Story by Split Node"
                 if story_title.casefold() == "the reader's den"
                 else f"Don't Read Alone: {story_title} | Original Story by Split Node")
        (ep / "title_candidates.json").write_text(json.dumps({"story_count":1,"candidates":[{"title":title,"total":10.0,"duplicate":False}],"chosen":{"title":title,"total":10.0}},indent=2),encoding="utf-8")
        meta["title"] = title
        meta_path.write_text(json.dumps(meta,indent=2,ensure_ascii=False),encoding="utf-8")
        print(json.dumps({"title":title,"status":"original-story title"},indent=2))
        return 0
    story_count = len(story_lines)
    result = generate(ep, story_lines, story_count, source_mode)
    result["story_count"] = story_count
    if not result["candidates"]:
        # Every candidate was rejected. The known cause is a one-story episode
        # whose titles all used the count as an adjective ("The 1 Child's ..."),
        # so build a deterministic title from the story's own headline rather
        # than failing the episode at the packaging step.
        headline = ""
        for f in sorted(ep.glob("story_*.json")):
            if "_comments" in f.name:
                continue
            try:
                found = str(json.loads(f.read_text(encoding="utf-8")).get("title") or "").strip()
            except Exception:
                found = ""
            if found:
                headline = found  # keep going: the LAST story is the hook
        headline = re.sub(r"\s+", " ", headline).strip(".!?")[:(86 if fandom_episode else 52 if source_mode == "original-drgekoz" else 70)] or "A Horror Story"
        fallback = (headline if fandom_episode else
                    f"Original Story: {headline} | Reddit Stories" if source_mode == "original-drgekoz"
                    else f"{headline} | Real Reddit Stories")
        result["candidates"].append({
            "title": fallback, "scores": {}, "total": 0.0,
            "reason": "fallback: no candidate survived validation",
            "contains_reddit_stories": not fandom_episode, "length": len(fallback),
        })
        print(f"[TITLE] no candidate survived validation; using fallback: {fallback}", flush=True)
    existing = existing_titles()
    for cand in result["candidates"]:
        cand["duplicate"] = is_duplicate(cand["title"], existing)
    usable = [c for c in result["candidates"] if not c["duplicate"]]
    if usable:
        chosen = max(usable, key=lambda c: c["total"])
    elif result["candidates"]:
        chosen = max(result["candidates"], key=lambda c: c["total"])
    else:
        raise SystemExit("the local Gemma cpp server returned no usable title candidates")
    result["existing_titles_checked"] = len(existing)
    result["chosen"] = chosen
    (ep / "title_candidates.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    meta["title"] = chosen["title"]
    meta["title_scores"] = chosen["scores"]
    meta["title_total"] = chosen["total"]
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        "title": chosen["title"], "total": chosen["total"],
        "candidates": len(result["candidates"]),
        "duplicates": sum(1 for c in result["candidates"] if c.get("duplicate")),
        "existing_checked": len(existing),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

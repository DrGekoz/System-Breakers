"""Build the torrent shopping list from the concept lexicon + episode analysis."""
from __future__ import annotations

import csv
import json
import re
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJ / "python"))

import sfx_concepts as c  # noqa: E402

BS = chr(92)
SUFFIX_WORDS = {"ed", "ing", "s", "es", "d", "ies", "ated", "ted", "ped", "ned",
                "ked", "led", "sed", "zed", "red", "ged", "bed", "ded", "med"}
STOPWORDS = {"the", "and", "with", "from", "that", "this", "into", "over", "onto",
             "his", "her", "was", "were", "had", "been", "was", "are", "its"}


def _clean(piece: str) -> str:
    out = re.sub("[^a-z0-9 .'-]", "", piece.replace(BS, ""))
    out = out.strip(" .'-")
    return STEM_FIX.get(out, out)


# Regex stems the extractor can leave behind -> the word a torrent would use.
STEM_FIX = {
    "whiske": "whiskey", "whisk": "whiskey", "trickl": "trickle", "clapp": "clap",
    "struggl": "struggle", "shov": "shove", "wrestl": "wrestle", "shatters": "shatter",
    "exorcis": "exorcise", "sneez": "sneeze", "mosquitoe": "mosquito", "flapp": "flap",
    "crinkl": "crinkle", "shuffl": "shuffle", "scribbl": "scribble", "cawed": "caw",
    "whin": "whine", "scurry": "scurry", "gallop": "gallop", "rattled": "rattle",
    "squeaks": "squeak", "chuckle": "chuckle",
}


def aliases(rx: str, concept: str, limit: int = 16) -> list[str]:
    """Human-readable search words for a concept.

    A group glued to a word stem (`bark(?:ed|ing)?`) is a SUFFIX set - the stem is
    the alias. A standalone group (`(?:wolf|wolves|bear)`) is a real synonym list -
    every alternative is an alias. Plain words outside groups count too.
    """
    out: list[str] = []

    def add(word: str) -> None:
        w = _clean(word)
        if (len(w) < 3 or w in out or w in SUFFIX_WORDS or w in STOPWORDS
                or not re.fullmatch(r"[a-z][a-z .'-]*", w)):
            return
        out.append(w)

    add(concept)

    # \s \d \w are separators, not letters - expand them before tokenising so
    # "the\s+" becomes "the", not "thes"
    scrubbed = rx
    for esc, rep in ((BS + "s", " "), (BS + "d", " "), (BS + "w", " "), (BS + "b", " ")):
        scrubbed = scrubbed.replace(esc, rep)

    # groups, with the character that precedes them
    for m in re.finditer(r"\((\?:)?([^()]*)\)", scrubbed):
        prev = scrubbed[m.start() - 1] if m.start() else ""
        stem = re.search(r"([a-z]{3,})$", scrubbed[:m.start()], re.I)
        if prev.isalpha() and stem:
            # suffix group ("trickl(?:e|ed|ing)", "bark(?:ed|ing)?", "whisk(?:e)?y"):
            # the stem is the word, a lone-vowel alternative rebuilds the base form,
            # and any letters right after the group complete it (whisk + e + y).
            base = stem.group(1)
            single = [a for a in m.group(2).split("|") if len(a) == 1]
            tail = re.match(r"([a-z]{1,2})(?![a-z(])", scrubbed[m.end():])
            add(base + (single[0] if single else "") + (tail.group(1) if tail else ""))
        else:
            for alt in m.group(2).split("|"):
                for word in re.split(r"\s+", alt):
                    add(word)

    # plain words outside groups
    stripped = re.sub(r"\([^()]*\)", " ", scrubbed)
    for word in re.split(r"\W+", stripped):
        add(word)

    return out[:limit]


def main() -> int:
    analysis = json.loads((PROJ / "temp/corpus_sfx_analysis.json").read_text(encoding="utf-8"))
    occur = analysis["occurrences"]
    eps_per = analysis["episodes_per_concept"]
    never = set(analysis["never_triggered"])

    rows = []
    for name, query, category, rx in c.CONCEPTS:
        n = int(occur.get(name, 0))
        rows.append({
            "concept": name, "category": category, "query": query,
            "occurrences": n, "episodes": len(eps_per.get(name, [])),
            "priority": ("rare" if name in never else
                         "core" if n >= 60 else
                         "common" if n >= 15 else "occasional"),
            "aliases": aliases(rx, name),
        })

    ordered = sorted(rows, key=lambda r: (r["category"], -r["occurrences"]))

    txt = [
        "SFX REQUIRED LIST - Deleted Reddit Stories",
        "=" * 72,
        f"generated {time.strftime('%Y-%m-%d %H:%M')} | {len(rows)} sound concepts",
        "",
        "Source of truth: python/sfx_concepts.py (the pipeline's own lexicon).",
        "'fired' = occurrences across the story text of episodes 001-025 (24 of the 25",
        "have transcripts; ep003 predates the format). 174 of 187 concepts fire.",
        "",
        "HOW TO USE WITH THE TORRENT: match the ALIASES line against filenames.",
        "Grab 3 variants per concept where the pack has them - the pipeline picks one",
        "per cue and normalises level itself. Prefer SHORT DRY one-shots; anything that",
        "is a sustained environment (rain, crowd, forest, bar, school...) is used as a",
        "LOOP and is tagged [LOOP] below.",
        "",
    ]
    loop_cats = {"weather", "public", "nature"}
    by_cat: dict[str, list[dict]] = {}
    for r in ordered:
        by_cat.setdefault(r["category"], []).append(r)

    for cat, items in by_cat.items():
        txt.append("")
        txt.append(f"### {cat.upper()} ({len(items)})")
        txt.append("-" * 72)
        for r in items:
            tags = []
            if r["priority"] == "rare":
                tags.append("RARE")
            if cat in loop_cats:
                tags.append("LOOP")
            head = f"{r['concept']}"
            if tags:
                head += "  [" + "][".join(tags) + "]"
            txt.append(f"{head}   fired {r['occurrences']}x in {r['episodes']} eps")
            txt.append(f"    aliases: {', '.join(r['aliases'])}")
            txt.append(f"    search : {r['query']}")

    (PROJ / "SFX-REQUIRED-LIST.txt").write_text("\n".join(txt) + "\n", encoding="utf-8")

    with (PROJ / "SFX-REQUIRED-LIST.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["concept", "category", "priority",
                                           "occurrences", "episodes", "query", "aliases"])
        w.writeheader()
        for r in ordered:
            w.writerow({**r, "aliases": "; ".join(r["aliases"])})

    counts = {p: sum(1 for r in rows if r["priority"] == p)
              for p in ("core", "common", "occasional", "rare")}
    print(f"wrote SFX-REQUIRED-LIST.txt + .csv  ({len(rows)} concepts)  {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

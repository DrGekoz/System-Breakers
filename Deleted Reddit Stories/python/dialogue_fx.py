"""Dialogue treatment - put the quoted speaker "inside the world".

The narrator reads the story dry, standing outside it. When a CHARACTER speaks
(quoted dialogue), the channel wants that voice to sit in the scene the story
describes: a small room, a hall, a cave, the far end of a phone line. This
module splits a paragraph into narration and dialogue runs and applies a
variable-level ffmpeg effect chain to the dialogue runs only.

How the audio is built (see master_episode_pipeline.paragraph_merged_tts):
the paragraph's ordered parts are synthesised as SEPARATE Higgs calls and
concatenated back into the SAME `NNNN.wav` the pipeline has always consumed -
so cards, manifests, timing measurement and the final render need no changes.

Dialogue-space treatments use the Reach Faust ``re.jpverb`` engine, compiled
offline with FaustWasm and configured by checked-in Reach factory presets.
Radio/muffled/wall use their voice-shaping filters in addition to the reverb.
Dread stays a 50/50 dry voice plus simultaneous octave-down double. Each space
renders the full Reach ReverbTime tail before quote-level normalization.

Kill switch: DRS_DIALOGUE_FX=0 restores the single-call-per-paragraph path.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402

try:
    import sound_meta
except Exception:  # pragma: no cover - direct script run
    import importlib
    sound_meta = importlib.import_module("sound_meta")

# Reach/JPVerb factory settings are parsed from the checked-in factory XML.
PRESETS: dict[str, dict] = {
    "room": {"reach_preset": "room", "reverb_time_override": 1.0 / 3.0,
             "tail": 1.00, "post": "", "desc": "Reach Party next door profile, fuller-band room; tail matched to wall (1.00s) so the default inside voice decays cleanly"},
    "hall": {"reach_preset": "hall", "tail": 4.97, "post": "lowpass=f=6500", "desc": "Reach Charlet hall"},
    "cave": {"reach_preset": "stairwell", "tail": 1.98, "post": "highpass=f=110", "desc": "identical to stairwell"},
    "radio": {"wet_fraction": 0.0, "tail": 0.0, "post": "highpass=f=520,lowpass=f=3100", "desc": "dry radio / television / phone speaker-band filter"},
    "muffled": {"reach_preset": "muffled", "tail": 1.73, "post": "lowpass=f=1150", "desc": "Reach Elliot muffled-space"},
    "dread": {"wet_mix": 0.50, "tail": 0.25, "post": "rubberband=pitch=0.5:tempo=1.0", "desc": "demons, monsters and similar threats: 50/50 dry voice with octave-down double; no reverb"},
    "mirror": {"reach_preset": "mirror", "tail": 1.00, "post": "", "desc": "ghosts, spirits, entities, or a reflection speaking back"},
    "outside": {"reach_preset": "outside", "wet_fraction": 0.05, "tail": 7.07, "post": "highpass=f=160,lowpass=f=10000", "desc": "almost-dry open air, retaining the high/low-pass treatment"},
    "wall": {"reach_preset": "wall", "tail": 1.00, "post": "lowpass=f=1800", "desc": "voice explicitly heard from the other side of a wall only"},
    "basement": {"reach_preset": "basement", "tail": 1.00, "post": "lowpass=f=6000", "desc": "Reach Vault 313 basement"},
    "stairwell": {"reach_preset": "stairwell", "tail": 1.98, "post": "highpass=f=110", "desc": "Reach Eisenbahn stairwell"},
    "attic": {"reach_preset": "attic", "tail": 5.88, "post": "", "desc": "Reach Aina attic"},
    "car": {"reach_preset": "car", "tail": 0.25, "post": "highpass=f=150,lowpass=f=6500", "desc": "Reach Standard car cabin with quarter-length tail"},
    "submerged": {"reach_preset": "submerged", "tail": 12.00, "post": "lowpass=f=900", "desc": "Reach Humanoid Machine submerged space"},
}

DEFAULT_PRESET = os.environ.get("DRS_DIALOGUE_FX_PRESET", "room")
if DEFAULT_PRESET not in PRESETS:
    DEFAULT_PRESET = "room"
DEFAULT_INTENSITY = float(os.environ.get("DRS_DIALOGUE_FX_INTENSITY", "0.5"))
# Applied to every dialogue paragraph that the plan does not override.
DEFAULT_FX = {"preset": DEFAULT_PRESET, "intensity": DEFAULT_INTENSITY}
# Paragraphs whose ENTIRE text is one quoted run use a single call with the
# effect baked over the whole clip; only mixed paragraphs are split.
MIN_RUN_CHARS = 30          # a shorter narration run between two dialogue runs
                            # is absorbed into the dialogue (speech tags etc.)
DEFAULT_META_SILENCE_S = 1.4
FX_TAIL_PAD_S = 0.25

_QUOTE_RE = re.compile(r"\u201c([^\u201d]+)\u201d|\"([^\"]+)\"|\u2018([^\u2019]+)\u2019")
_VERB = (r"(?:said|says|whispered|whispers|yelled|yells|shouted|shouts|"
         r"screamed|screams|mumbled|mumbles|murmured|murmurs|asked|asks|"
         r"replied|replies|answered|answers|hissed|hisses|breathed|breathes|"
         r"stammered|stuttered|begged|pleaded|sobbed|cried|laughed|snapped|"
         r"snarled|growled|spat|spits|added|adds|continued|continues|called|"
         r"shrieked|wailed|moaned|chorused|echoed|whimpered|pleaded)")
_VERB_RE = re.compile(r"\b" + _VERB + r"\b", re.I)
_SPEECH_CONTEXT_RE = re.compile(r"\b(?:said|says|asked|asks|replied|replies|answered|answers|whispered|whispers|shouted|shouts|yelled|yells|called|calls|muttered|murmured|hissed|cried|sobbed|screamed|stammered|stuttered)\b", re.I)
_SINGLE_QUOTE_RE = re.compile(r"(?<![\w'])'((?:[^'\n]|(?<=\w)'(?=\w))+)'")


def _explicit_quote_matches(text: str):
    """Yield balanced spans; internal apostrophes remain part of the matched span."""
    candidates=[]
    pattern=re.compile(r"(?<!\w)'((?:[^'\n]|(?<=\w)'(?=\w))+)'(?=\W|$)|“([^”]+)”|\"([^\"]+)\"|‘([^’]+)’")
    for m in pattern.finditer(text):
        body=next((g for g in m.groups() if g is not None),"")
        if not body.strip(): continue
        start,end=m.start(),m.end();raw=m.group(0)
        left=text[max(0,start-100):start].rstrip();right=text[end:min(len(text),end+100)]
        speech=bool(_SPEECH_CONTEXT_RE.search(left) or re.match(r"\s*[,;:]?\s*(?:she|he|they|I|we|you|[A-Z][a-z]+)\s+(?:said|asked|replied|answered|whispered|shouted)\b",right))
        term=bool(re.search(r"\b(?:word|term|phrase|label|called|named|means|meaning|nickname|title|uses?|such as|for example|written as|e\.g\.)\s*$",left,re.I))
        # For quote spans we retain candidates; semantic route is decided later.
        candidates.append((start,end,raw,body))
    return candidates


_PULLBACK_RE = re.compile(r"(\b[a-z][^.!?\"\u201c\u201d]{0,44}?\b" + _VERB + r"\b)[,\s:]*$", re.I)
_PULLFWD_RE = re.compile(r"^([^.!?\"\u201c\u201d]{0,44}?\b" + _VERB + r"\b[^.!?\"\u201c\u201d]{0,20}?[.!?])", re.I)


class ParagraphPlan:
    """What to do with one paragraph: parts, effects, and what was removed."""

    __slots__ = ("parts", "removed", "silent", "silence_seconds", "fx")

    def __init__(self, parts, removed=None, silent=False, silence_seconds=0.0, fx=None):
        self.parts = parts                    # [{"kind": "narration"|"dialogue", "text": str, "fx": dict|None}]
        self.removed = removed or []          # [{"raw": ..., "inner": ..., "prompt": ...}] meta spans taken out
        self.silent = silent                  # True -> write a silence beat instead of speech
        self.silence_seconds = silence_seconds
        self.fx = fx                          # paragraph-level assignment used, for audit

    def spoken_text(self) -> str:
        return " ".join(p["text"] for p in self.parts).strip()




def _single_quote_route(text: str, start: int, end: int, body: str) -> str:
    """Bounded local-LLM decision; fail closed to emphasized narration."""
    from drs_llm_config import configure_drs_llm
    import json, urllib.request
    cfg=configure_drs_llm()
    prompt=("Classify whether quoted text is actual character speech or a term/example/scare quote in narration. "
            "Return JSON only with route equal to dialogue or emphasis. Default emphasis unless clearly a spoken turn. "
            f"Context: {text[max(0,start-180):min(len(text),end+180)]}\nSpan: {body}")
    req=urllib.request.Request(cfg["completion_url"],data=json.dumps({"model":cfg["model"],"messages":[{"role":"user","content":prompt}],"temperature":0,"max_tokens":40}).encode(),headers={"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=8) as r: payload=json.loads(r.read())
        content=payload["choices"][0]["message"]["content"]
        parsed=json.loads(content[content.find("{"):content.rfind("}")+1])
        return parsed["route"] if parsed.get("route") in {"dialogue","emphasis"} else "emphasis"
    except Exception:
        return "emphasis"



    def _quote_context(self, text, start, end, body):
        left=text[max(0,start-180):start];right=text[end:min(len(text),end+180)]
        ctx=("Decide if this span is actual spoken dialogue, a quoted term, or a scare/example quote. "
             "Reply JSON {route: dialogue|emphasis}. Keep as emphasis for terms, labels, titles, irony, examples, or reported wording. "
             "Actual conversation can omit repeated speaker tags after a clear two-speaker exchange, but stops at interruption/change. "
             f"Context: {left}<SPAN>{body}</SPAN>{right}")
        return ctx




def _dialogue_route(text: str,start: int,end: int,body: str,raw: str) -> str:
    """Heuristic positive evidence; ambiguous quoted terms remain narration."""
    left=text[max(0,start-140):start];right=text[end:min(len(text),end+140)]
    # A reported silent/nonverbal phrase may contain quotation marks but is not
    # character speech. This guard must precede broad attribution verbs nearby.
    if re.search(r"\b(?:silent|unspoken|unvoiced|unheard|thought|imagined)\s*$", left, re.I):
        return "emphasis"
    if re.search(r"\b(?:word|term|phrase|label|called|named|means|nickname|title|printed|written|appeared|read|displayed)\b",left,re.I):
        return "emphasis"
    if re.search(r"[.!?]\s+",left):
        return "emphasis"
    if re.search(r"\b(?:said|says|asked|asks|replied|replies|answered|answers|whispered|whispers|shouted|yells|yelled|called|muttered|murmured|hissed|stammered|stuttered)\b",left,re.I):
        return "dialogue"
    if re.match(r"\s*[,;:]?\s*(?:she|he|they|I|we|you|[A-Z][a-z]+)\s+(?:said|asked|replied|answered|whispered|shouted)\b",right):
        return "dialogue"
    if not left.strip() and not right.strip() and body.strip():
        return "dialogue"
    return "emphasis"



def _split_dialogue_runs_indexed(text: str) -> list[tuple[str, str, int | None]]:
    """Only positively classified speech gets dialogue voice treatment."""
    quotes=list(_explicit_quote_matches(text)); accepted=[]; stream_established=False; last_dialogue_end=None
    for start,end,raw,body in quotes:
        left=text[max(0,start-100):start].rstrip()
        right=text[end:min(len(text),end+100)]
        lexical=bool((start>0 and text[start-1].isalnum()) or (end<len(text) and text[end].isalnum()))
        term=bool(re.search(r"\b(?:word|term|phrase|label|called|named|means|nickname|title|uses?|such as|for example|written as|e\.g\.)\s*$",text[max(0,start-100):start],re.I) or re.search(r"\b(?:word|phrase|term)\b.*\b(?:printed|written|displayed|read)\b",body,re.I))
        route=_dialogue_route(text,start,end,body,raw)
        if route=="dialogue" and not lexical and not term:
            accepted.append((start,end,raw,body));stream_established=True;last_dialogue_end=end
        elif (stream_established and last_dialogue_end is not None and not lexical and not term
              and len(text[last_dialogue_end:start].strip())<=24
              and not re.search(r"\b(?:word|term|phrase|called|named|printed|written)\b",text[last_dialogue_end:start],re.I)):
            accepted.append((start,end,raw,body));last_dialogue_end=end
        elif re.search(r"[.!?]\s+",text[last_dialogue_end or 0:start]):
            stream_established=False;last_dialogue_end=None
    runs=[];pos=0
    for idx,(start,end,raw,body) in enumerate(accepted,1):
        if text[pos:start].strip(): runs.append(("narration",text[pos:start].strip(),None))
        runs.append(("dialogue",body.strip(),idx));pos=end
    if text[pos:].strip(): runs.append(("narration",text[pos:].strip(),None))
    if not runs and text.strip(): runs=[("narration",re.sub(r"\s+"," ",text).strip(),None)]
    return [(k,re.sub(r"\s+"," ",v).strip(),i) for k,v,i in runs if v.strip()]


def indexed_runs_from_quote_assignments(text: str, assignments: list[dict] | None):
    """Recover TTS dialogue spans after text classification removed quote marks.

    Assignment phrases must map uniquely, contiguously, and in-order to words
    that remain in the classified text. Any ambiguity returns None, leaving the
    normal quote parser in control.
    """
    assignments = [a for a in (assignments or []) if isinstance(a, dict)]
    if not assignments:
        return None
    words = list(re.finditer(r"[a-z0-9]+", text, re.I))
    tokens = [m.group(0).casefold() for m in words]
    ranges = []
    seen = set()
    for item in assignments:
        try:
            quote_index = int(item.get("quote_index"))
        except (TypeError, ValueError):
            return None
        quote_tokens = re.findall(r"[a-z0-9]+", str(item.get("quote") or "").casefold())
        if quote_index <= 0 or quote_index in seen or not quote_tokens:
            return None
        seen.add(quote_index)
        hits = [i for i in range(len(tokens) - len(quote_tokens) + 1)
                if tokens[i:i + len(quote_tokens)] == quote_tokens]
        if len(hits) != 1:
            return None
        start_word = hits[0]
        start, end = words[start_word].start(), words[start_word + len(quote_tokens) - 1].end()
        ranges.append((start, end, quote_index))
    ranges.sort()
    if any(ranges[i][0] < ranges[i - 1][1] for i in range(1, len(ranges))):
        return None
    runs = []
    cursor = 0
    for start, end, quote_index in ranges:
        if text[cursor:start].strip():
            runs.append(("narration", text[cursor:start].strip(), None))
        runs.append(("dialogue", text[start:end].strip(), quote_index))
        cursor = end
    if text[cursor:].strip():
        runs.append(("narration", text[cursor:].strip(), None))
    return runs



def split_story_dialogue_runs(paragraphs: list[str],
                              voice_action_tags: set[str] | frozenset[str] | None = None
                              ) -> list[list[tuple[str, str, int | None]]]:
    """Shared single-pass quote router; explicit/ambiguous cues have safe fallback."""
    return [_split_dialogue_runs_indexed(p) for p in paragraphs]


def _clean_quote_dialogue_text(text: str) -> str:
    stripped=text.strip()
    if len(stripped)>=2 and (stripped[0],stripped[-1]) in {("'","'"),("\"","\""),("“","”"),("‘","’")}:
        return stripped[1:-1].strip()
    return text


def split_dialogue_runs(text: str) -> list[tuple[str, str]]:
    """Split narration/dialogue, ignoring quote markers that contain only whitespace."""
    return [(kind, _clean_quote_dialogue_text(part) if kind=="dialogue" else part)
            for kind,part,_ in _split_dialogue_runs_indexed(text)]


def _quote_key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").casefold()))


def _fx_for_quote(run_text: str, fallback: dict | None,
                  quote_fx: list[dict] | None, quote_index: int | None = None) -> dict:
    """Resolve dialogue FX only for parser-confirmed dialogue spans."""
    entries = [x for x in (quote_fx or []) if isinstance(x, dict) and x.get("quote")]
    if quote_index is not None:
        for entry in entries:
            try:
                if int(entry.get("quote_index",0)) == quote_index:
                    return _fx_for(entry)
            except (TypeError,ValueError):
                pass
    return _fx_for(fallback) if quote_index is not None else {"preset":"room","intensity":0.0}


def _strip_action_cues(text: str, allowed: set[str] | frozenset[str] | None) -> str:
    if not allowed:
        return text
    return re.sub(r"\(([^()]+)\)\s?",
                  lambda m: "" if m.group(1).strip().lower() in allowed else m.group(0),
                  text)


def plan_paragraph(text: str, strip_set: set[str] | None = None,
                   fx: dict | None = None,
                   meta_beats: dict[str, float] | None = None,
                   dialogue_fx_enabled: bool = True,
                   quote_fx: list[dict] | None = None,
                   indexed_runs: list[tuple[str, str, int | None]] | None = None,
                   voice_action_tags: set[str] | frozenset[str] | None = None) -> ParagraphPlan:
    """Decide the synthesis shape for one paragraph.

    *strip_set* is the set of approved meta-span RAW strings for this story.
    *fx* is the paragraph's dialogue assignment ({"preset","intensity"}); the
    default assignment applies when the caller has none.
    """
    original = text
    removed: list[dict] = []
    speech = text
    if strip_set:
        speech, removed_raws = sound_meta.strip_spans(text, strip_set)
        beats = meta_beats or {}
        for raw in removed_raws:
            removed.append({"raw": raw,
                            "prompt": beats.get(raw, {}).get("prompt") if isinstance(beats.get(raw), dict) else None,
                            "beat_seconds": beats.get(raw, {}).get("beat_seconds", DEFAULT_META_SILENCE_S)
                            if isinstance(beats.get(raw), dict) else DEFAULT_META_SILENCE_S})
    if sound_meta.is_effectively_empty(speech):
        # Whole paragraph was sound directions: a silence beat the planner
        # anchors its generated sound on. Duration = the longest beat, so a
        # single *BANG* still gets its ~1.4 s, and a burst of them does not
        # stack into a 6-second hole.
        beats_list = [r.get("beat_seconds") or DEFAULT_META_SILENCE_S for r in removed] or [DEFAULT_META_SILENCE_S]
        return ParagraphPlan([], removed=removed, silent=True,
                             silence_seconds=min(6.0, max(beats_list)), fx=None)
    if not dialogue_fx_enabled:
        return ParagraphPlan([{"kind": "narration", "text": speech, "fx": None}],
                             removed=removed)
    indexed_runs = indexed_runs if indexed_runs is not None else _split_dialogue_runs_indexed(speech)
    runs = [(kind, run_text) for kind, run_text, _ in indexed_runs]
    if quote_fx is not None:
        quoted_runs = [(quote_index, text) for kind, text, quote_index in indexed_runs
                       if kind == "dialogue"]
        expected_indices = [idx for idx, _ in quoted_runs]
        by_index = {}
        for entry in quote_fx:
            try:
                idx = int(entry.get("quote_index", 0))
            except (AttributeError, TypeError, ValueError):
                raise ValueError("Dialogue-FX plan contains an invalid quote_index")
            if idx in by_index:
                raise ValueError(f"Dialogue-FX plan repeats quote_index {idx} in this paragraph")
            if idx not in expected_indices:
                warnings.warn(
                    f"Ignoring ungrounded Dialogue-FX quote_index {idx}; "
                    f"recognized dialogue indices are {expected_indices!r}",
                    RuntimeWarning, stacklevel=2)
                continue
            by_index[idx] = entry
        missing_indices = [idx for idx in expected_indices if idx not in by_index]
        if missing_indices:
            # Old/partially parsed episode plans can omit quote assignments.
            # Keep rendering safely with the deterministic neutral-room default;
            # never infer a more specific acoustic treatment from missing data.
            for idx in missing_indices:
                actual = next(text for quote_idx, text in quoted_runs if quote_idx == idx)
                by_index[idx] = {"quote_index": idx, "quote": actual,
                                 "preset": "room", "intensity": 0.5,
                                 "source": "deterministic_missing_quote_fallback"}
        for idx, actual in quoted_runs:
            entry = by_index[idx]
            if _quote_key(entry.get("quote")) != _quote_key(
                    _strip_action_cues(actual, voice_action_tags)):
                raise ValueError(
                    f"Dialogue-FX quote_index {idx} mismatch: assigned="
                    f"{str(entry.get('quote') or '')[:180]!r}; "
                    f"actual={str(actual)[:180]!r}; source={speech[:240]!r}")
        quote_fx = list(by_index.values())
    if not runs:
        return ParagraphPlan([{"kind": "narration", "text": speech, "fx": None}],
                             removed=removed)
    if len(runs) == 1:
        kind, run_text = runs[0]
        quote_index = indexed_runs[0][2]
        if kind == "dialogue":
            # Whole paragraph is the character speaking - one call, whole
            # clip treated.
            if quote_index is not None and quote_index not in by_index:
                quote_fx = list(quote_fx or []) + [{
                    "quote_index": quote_index, "quote": run_text,
                    "preset": "room", "intensity": 0.5,
                    "source": "deterministic_missing_quote_fallback"}]
            return ParagraphPlan([{"kind": "dialogue", "text": run_text,
                                   "quote_index": quote_index,
                                   "fx": _fx_for_quote(run_text, fx, quote_fx, quote_index)}],
                                 removed=removed,
                                 fx=_fx_for_quote(run_text, fx, quote_fx, quote_index))
        return ParagraphPlan([{"kind": "narration", "text": run_text, "fx": None}],
                             removed=removed)
    parts = []
    any_fx = False
    by_index = {int(entry.get("quote_index", 0)): entry for entry in (quote_fx or [])}
    for kind, run_text, quote_index in indexed_runs:
        if kind == "dialogue":
            if quote_index not in by_index:
                quote_fx = list(quote_fx or []) + [{
                    "quote_index": quote_index, "quote": run_text,
                    "preset": "room", "intensity": 0.5,
                    "source": "deterministic_missing_quote_fallback"}]
            parts.append({"kind": kind, "text": run_text,
                          "quote_index": quote_index,
                          "fx": _fx_for_quote(run_text, fx, quote_fx, quote_index)})
            any_fx = True
        else:
            parts.append({"kind": kind, "text": run_text, "fx": None})
    return ParagraphPlan(parts, removed=removed, fx=_fx_for(fx) if any_fx else None)


def _fx_for(fx: dict | None) -> dict:
    fx = fx or {}
    preset = str(fx.get("preset") or DEFAULT_PRESET)
    if preset not in PRESETS:
        preset = DEFAULT_PRESET
    try:
        intensity = float(fx.get("intensity", DEFAULT_INTENSITY))
    except (TypeError, ValueError):
        intensity = DEFAULT_INTENSITY
    return {"preset": preset, "intensity": max(0.05, min(1.0, intensity))}


def apply_preset(src: Path | str, dst: Path | str, preset: str, intensity: float) -> Path:
    """Apply the mapped Reach factory JPVerb treatment to one quote only.

    The exact preset controls configure the wet Faust render; Reach's inner and
    global wet/dry gains are then applied. Quote tails remain isolated from
    adjacent narration and the processed output is normalized afterward.
    """
    spec = PRESETS.get(preset) or PRESETS[DEFAULT_PRESET]
    dst = Path(dst)
    amount = max(0.0, min(1.0, float(intensity)))
    source_duration = float(subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(src)], text=True).strip())
    tail_pad = float(spec.get("tail", FX_TAIL_PAD_S))
    output_duration = source_duration + tail_pad
    wet = max(0.0, min(0.95, float(spec.get("wet_mix", 0.0)) * amount / 0.5))
    dry = 1.0 - wet
    dry_db = 20.0 * math.log10(max(1e-6, dry))
    wet_db = 20.0 * math.log10(max(1e-6, wet)) if wet else -120.0
    post = str(spec.get("post", "")).strip()
    wet_path = None

    if spec.get("reach_preset") and float(spec.get("wet_fraction", 1.0)) > 0.0:
        import reach_reverb as _reach
        reach_settings = _reach.factory_settings(spec["reach_preset"])
        tail_pad = max(0.0, float(spec.get("tail", reach_settings["tail_s"])))
        output_duration = source_duration + tail_pad
        wet_path = dst.with_name(dst.stem + ".reach_wet.wav")
        overrides = ({"ReverbTime": float(spec["reverb_time_override"])}
                     if spec.get("reverb_time_override") is not None else None)
        rendered = _reach.render_reach_wet(src, wet_path, spec["reach_preset"],
                                           output_duration, parameter_overrides=overrides)
        dry_gain, wet_gain = _reach.effective_mix(
            rendered, amount, wet_fraction_override=spec.get("wet_fraction"))
        dry_db = 20.0 * math.log10(max(1e-8, dry_gain))
        wet_db = 20.0 * math.log10(max(1e-8, wet_gain))
        graph = (
            f"[0:a]apad=pad_dur={tail_pad:.3f},atrim=duration={output_duration:.6f},"
            f"volume={dry_db:.6f}dB[d];"
            f"[1:a]atrim=duration={output_duration:.6f},volume={wet_db:.6f}dB[w];"
            "[d][w]amix=inputs=2:weights=1 1:normalize=0"
        )
        inputs = [FFMPEG, "-y", "-v", "error", "-i", str(src), "-i", str(wet_path)]
    elif preset == "dread":
        # Dread remains exactly the 50/50 dry voice + octave-down double.
        branch_db = 20.0 * math.log10(0.5)
        post = ""
        graph = (
            f"[0:a]apad=pad_dur={tail_pad:.3f},asplit=2[drysrc][low];"
            f"[low]rubberband=pitch=0.5:tempo=1.0,"
            f"atrim=duration={output_duration:.6f},volume={branch_db:.6f}dB[double];"
            f"[drysrc]atrim=duration={output_duration:.6f},volume={branch_db:.6f}dB[dry];"
            "[dry][double]amix=inputs=2:weights=1 1:normalize=0"
        )
        inputs = [FFMPEG, "-y", "-v", "error", "-i", str(src)]
    else:
        graph = f"[0:a]apad=pad_dur={tail_pad:.3f},atrim=duration={output_duration:.6f}"
        inputs = [FFMPEG, "-y", "-v", "error", "-i", str(src)]

    if post:
        graph += f",{post}"
    graph += (
        f",atrim=duration={output_duration:.6f},asetpts=PTS-STARTPTS,"
        "aformat=sample_rates=48000:channel_layouts=mono[out]"
    )
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    raw = dst.with_suffix(".raw.wav")
    cmd = inputs + ["-filter_complex", graph, "-map", "[out]", "-c:a", "pcm_f32le", str(raw)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        import audio_normalization as _norm
        _norm.normalize_peak_0db(raw, dst)
    finally:
        if raw.exists():
            raw.unlink()
        if wet_path is not None and wet_path.exists():
            wet_path.unlink()
    return dst


def duration_check(src: Path | str, dst: Path | str, tolerance_s: float = 0.03,
                   expected_tail_s: float = FX_TAIL_PAD_S) -> dict:
    """Measure isolated FX output against its dry quote clip; fail on spill."""
    def measured(path):
        return float(subprocess.check_output(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)], text=True).strip())
    source_s, fx_s = measured(Path(src)), measured(Path(dst))
    result = {"source_s": round(source_s, 6), "fx_s": round(fx_s, 6),
              "delta_s": round(fx_s - source_s, 6)}
    if abs(fx_s - (source_s + expected_tail_s)) > tolerance_s:
        result["verified"] = False
        raise RuntimeError(f"dialogue FX quote boundary changed unexpectedly: "
                           f"{src}={source_s:.6f}s {dst}={fx_s:.6f}s "
                           f"expected_tail={expected_tail_s:.3f}s")
    result["expected_tail_pad_s"] = expected_tail_s
    result["verified"] = True
    return result


def write_silence(path: Path | str, seconds: float) -> Path:
    """A silent PCM16 48 kHz mono WAV of `seconds`.

    Used for paragraphs that are pure sound directions: the narrator says
    nothing, the card holds for the beat, and the scene's effect plays over
    it. The wav still goes through the normal pipeline (probe -> manifest ->
    timeline), so nothing downstream needs a special case.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    seconds = max(0.2, float(seconds))
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", "anullsrc=r=48000:cl=mono", "-t", f"{seconds:.3f}",
         "-c:a", "pcm_s16le", str(path)],
        check=True, capture_output=True, text=True,
    )
    return path


DEFAULT_FX = {"preset": DEFAULT_PRESET, "intensity": DEFAULT_INTENSITY}


def fx_record(plan: ParagraphPlan) -> dict:
    """Audit record for the episode manifest."""
    return {
        "parts": [{"kind": p["kind"], "chars": len(p["text"]),
                   "fx": p["fx"], "quote_index": p.get("quote_index"),
                   "quote_text": p["text"] if p["kind"] == "dialogue" else None,
                   "text_head": p["text"][:60]} for p in plan.parts],
        "removed_meta": [r.get("raw") for r in plan.removed],
        "silent_beat_seconds": plan.silence_seconds if plan.silent else None,
        "paragraph_fx": plan.fx,
    }


if __name__ == "__main__":
    # Quick self-test: split a paragraph and show the plan.
    import json
    sample = ('She looked up. "Don\'t move," she whispered, "it can hear us." '
              'The floor creaked *creak* somewhere below. "Run!"')
    plan = plan_paragraph(sample, strip_set={"*creak*"})
    print(json.dumps(fx_record(plan), indent=2))
    assert any(p["kind"] == "dialogue" and p["fx"] for p in plan.parts), "dialogue runs must carry fx"
    assert plan.removed and plan.removed[0]["raw"] == "*creak*", "meta span must be removed"
    print("OK")

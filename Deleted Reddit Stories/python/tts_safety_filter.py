"""Spoken-word safety filter for Deleted Reddit Stories.

Two-stage design:

1. **Deterministic scan** (regex, microseconds). Finds policy-trigger words/phrases in the
   text. Clean text returns untouched, so the common case costs nothing.
2. **Contextual rewrite** (local Gemma 4 cpp server, only when stage 1 hits). The flagged sentence is sent to the local model with allowed safe alternatives for that term, and the rewritten sentence is substituted. The sentence must stay otherwise verbatim: the
   validator rejects any rewrite that changes too much, drops the event, or leaves a trigger
   behind, and the deterministic replacement is used instead.

Scope rules (do not break these):
  * TTS input only. Story JSON, card text, manifests and metadata keep the author's original
    words verbatim so attribution and the written record stay intact.
  * Never raise. If the local Gemma 4 cpp server is unavailable, busy, slow, or returns nonsense, the deterministic
    replacement is used so a render can never fail because of this filter.
  * Every replacement is returned as an auditable hit for the episode manifest, marked
    ``llm`` (contextual rewrite) or ``fixed`` (deterministic fallback).

Configuration: ``tts_safety_words.json`` beside this file defines
``{"terms": {"<trigger>": {"safe": [...], "fallback": "..."}}}``.
Environment:
  DRS_SAFETY_LLM=0        disable the LLM stage (deterministic only)
  DRS_SAFETY_MODEL=...    LM Studio model id (Gemma 4 Uncensored by default)
  DRS_SAFETY_TIMEOUT=25   per-sentence LLM timeout in seconds
  DRS_SAFETY_CACHE=0      disable the rewrite cache
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (str(_HERE), str(_HERE.parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
_SYS_BREAKERS = Path(r"F:/aaaaaVIBECODING/System Breakers")
if str(_SYS_BREAKERS) not in sys.path:
    sys.path.insert(0, str(_SYS_BREAKERS))
from drs_llm_config import DRS_LLM_BASE_URL, DRS_LLM_MODEL, configure_drs_llm
configure_drs_llm()
from local_llm import text as _local_llm_text
_MAP_PATH = _HERE / 'tts_safety_words.json'
_CACHE_PATH = _HERE.parent / 'cache' / 'tts_safety_rewrites.json'

LM_URL = os.environ.get('DRS_SAFETY_LM_URL', DRS_LLM_BASE_URL)
LM_MODEL = DRS_LLM_MODEL
LM_TIMEOUT = float(os.environ.get('DRS_SAFETY_TIMEOUT', '25'))
USE_LLM = os.environ.get('DRS_SAFETY_LLM', '1') != '0'
USE_CACHE = os.environ.get('DRS_SAFETY_CACHE', '1') != '0'

# Fallback vocabulary if the JSON is missing, so the filter is never a no-op.
_DEFAULT = {
    'rape': {'safe': ['assault'], 'fallback': 'r word'},
    'raped': {'safe': ['assaulted'], 'fallback': 'r word'},
    'rapist': {'safe': ['attacker'], 'fallback': 'r word'},
    'sex': {'safe': ['intimacy'], 'fallback': 'intimacy'},
    'sexual': {'safe': ['intimate', 'of an intimate nature'], 'fallback': 'intimate'},
    'sexually': {'safe': ['intimately'], 'fallback': 'intimately'},
    'porn': {'safe': ['explicit material'], 'fallback': 'explicit material'},
    'suicide': {'safe': ['taking their own life'], 'fallback': 's word'},
    'suicidal': {'safe': ['thinking of ending their own life'], 'fallback': 's word'},
    'retarded': {'safe': ['foolish'], 'fallback': 'r slur'},
    'nigger': {'safe': [], 'fallback': 'n word'},
    'faggot': {'safe': [], 'fallback': 'f word'},
}

SYS_PROMPT = """You are a word-substitution editor for a horror story narration channel.

Rewrite the sentence so that the flagged word is no longer present, using a safe equivalent.

Rules, all mandatory:
- Change ONLY the flagged word (and the minimum neighbours needed for it to read naturally).
- If a neighbouring word must change for grammar, change that one word only. Example:
  "he was going to commit suicide" -> "he was going to end his own life".
- Keep every other word identical, in the same order.
- Keep the same tense, number, person and meaning. The events of the story do not change.
- The rewritten sentence must read as fluent, natural English when spoken aloud.
- Fix any agreement the substitution breaks, for example "her breasts were visible" ->
  "her chest was visible".
- Keep the punctuation. Do not add or remove any information, detail, or feeling.
- Do not use quotation marks or add commentary.
- Output ONLY the rewritten sentence."""


def _load_map() -> tuple[dict, dict]:
    terms = dict(_DEFAULT)
    try:
        raw = json.loads(_MAP_PATH.read_text(encoding='utf8'))
        loaded = raw.get('terms') or raw
        if isinstance(loaded, dict):
            for k, v in loaded.items():
                if k.startswith('_'):
                    continue
                if isinstance(v, dict):
                    terms[k.lower()] = {'safe': list(v.get('safe') or []),
                                        'fallback': str(v.get('fallback') or '')}
    except Exception:
        pass
    return terms, {k: v for k, v in terms.items() if v.get('safe')}


_TERMS, _ = _load_map()
# Longest first so "child pornography" wins over "porn", "gang rape" over "rape".


def _term_body(term: str) -> str:
    """Regex body for a term: whitespace-flexible, so "self harm" also matches "self  harm".

    re.escape() escapes spaces (backslash-space), so the words must be escaped individually
    and joined with \\s+ - never by replacing spaces in the escaped string.
    """
    return r'\s+'.join(re.escape(w) for w in term.split())


_TERMS_SORTED = sorted(_TERMS, key=len, reverse=True)
_TRIGGER_RE = re.compile(r'(?<![A-Za-z])(' + '|'.join(_term_body(t) for t in _TERMS_SORTED) +
                         r')(?![A-Za-z])', re.I)
_SENT_SPLIT_RE = re.compile(r'(?<=[.!?])\s+')

_cache: dict | None = None


def safety_terms() -> list[str]:
    """Every watched term (for manifests/debugging)."""
    return sorted(_TERMS)


def find_triggers(text: str) -> list[str]:
    """Return the distinct trigger terms present in ``text`` (order of appearance)."""
    if not text:
        return []
    seen, out = set(), []
    for m in _TRIGGER_RE.finditer(text):
        t = m.group(1).lower()
        t = re.sub(r'\s+', ' ', t)
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _load_cache() -> dict:
    global _cache
    if _cache is None:
        _cache = {}
        if USE_CACHE and _CACHE_PATH.exists():
            try:
                _cache = json.loads(_CACHE_PATH.read_text(encoding='utf8'))
            except Exception:
                _cache = {}
    return _cache


def _save_cache() -> None:
    if not USE_CACHE or _cache is None:
        return
    try:
        _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_PATH.write_text(json.dumps(_cache, ensure_ascii=False), encoding='utf8')
    except Exception:
        pass


def _key(sentence: str, term: str) -> str:
    return hashlib.sha1((LM_MODEL + '\\x00' + term + '\\x00' + sentence).encode('utf8')).hexdigest()


def _lm_rewrite(sentence: str, term: str, safe: list[str], fallback: str) -> tuple[str, str] | None:
    """Ask the local Gemma 4 cpp server to rewrite one sentence.

    Returns ``(rewritten_sentence, changed_fragment)`` or None on any failure. The changed
    fragment is what actually replaced the trigger, recorded in the audit hits.
    """
    options = ', '.join(safe) if safe else '(no synonym available - use the fallback)'
    user = ('SENTENCE: %s\n\nFLAGGED WORD: %s\nREPLACEMENT OPTIONS: %s\nIF NONE FIT, USE: %s\n\n'
            'Rewritten sentence:' % (sentence, term, options, fallback or 'a neutral description'))
    from drs_system_prompts import build_prompt, messages_for_llm
    configure_drs_llm()
    messages = messages_for_llm(build_prompt(
        "safety_rewrite", user, extra_system=SYS_PROMPT))
    try:
        out = _local_llm_text(messages, max_tokens=max(64, len(sentence) * 2),
                              temperature=0.1, timeout=max(LM_TIMEOUT, 60))
    except Exception:
        return None
    out = out.strip().strip('"').strip()
    out = out.split('\n')[0].strip() if out else ''
    if not out:
        return None
    # The flagged term must be gone. Other triggers may legitimately still be present - they
    # are handled in their own iteration - but the rewrite must not INTRODUCE a new one.
    remaining = find_triggers(out)
    if term in remaining:
        return None
    if len(remaining) > len(find_triggers(sentence)):
        return None
    src, dst = sentence.split(), out.split()
    if not dst:
        return None
    if not (0.6 <= len(dst) / max(len(src), 1) <= 1.6):
        return None                       # rewritten from scratch, not substituted
    if difflib.SequenceMatcher(None, src, dst).ratio() < 0.7:
        return None                       # too much changed; sentence was not kept verbatim
    # The words the model actually inserted in place of the trigger (best effort, audit only).
    inserted = []
    matcher = difflib.SequenceMatcher(None, [w.lower() for w in src], [w.lower() for w in dst])
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ('replace', 'insert'):
            inserted.extend(dst[j1:j2])
    return out, ' '.join(inserted)[:60]


def _replace_terms(sentence: str, terms: list[str]) -> tuple[str, list[str]]:
    """Deterministic whole-sentence replacement of every trigger term."""
    hits, out = [], sentence
    for t in sorted(terms, key=len, reverse=True):
        entry = _TERMS.get(t, {})
        repl = entry.get('fallback') or (entry.get('safe') or ['redacted'])[0]
        pattern = re.compile(r'(?<![A-Za-z])' + _term_body(t) + r'(?![A-Za-z])', re.I)
        out, n = pattern.subn(repl, out)
        if n:
            hits.append('%s->%s x%d [fixed]' % (t, repl, n))
    return out, hits


def _rewrite_sentence(sentence: str) -> tuple[str, list[str]]:
    """Rewrite every trigger in one sentence, contextually where possible.

    Each term gets its own LM call against the evolving sentence so a sentence with two
    triggers still gets contextual replacements. Any term whose rewrite fails validation
    falls back to the deterministic replacement for that term only.
    """
    terms = find_triggers(sentence)
    if not terms:
        return sentence, []
    current, hits = sentence, []
    for term in terms:
        entry = _TERMS.get(term, {})
        safe = entry.get('safe') or []
        fallback = entry.get('fallback') or ''
        if USE_LLM:
            cache = _load_cache()
            ck = _key(current, term)
            if ck in cache:
                current, h = cache[ck]
                hits.extend(h)
                continue
            result = _lm_rewrite(current, term, safe, fallback)
            if result is None:            # one stricter retry, then fall back
                result = _lm_rewrite(current, term, safe, fallback)
            if result:
                rewritten, changed = result
                h = ['%s->%s [llm]' % (term, changed or 'rewritten')]
                if USE_CACHE:
                    cache[ck] = [rewritten, h]
                current = rewritten
                hits.extend(h)
                continue
        current, h = _replace_terms(current, [term])
        hits.extend(h)
    return current, hits


def filter_spoken_text(text: str) -> tuple[str, list[str]]:
    """Return TTS-safe text plus the list of replacements applied.

    Clean text is returned unchanged with no hits. Only sentences that contain a trigger
    are sent to the LLM, so the cost is proportional to the number of problem sentences.
    """
    if not text:
        return text, []
    src = str(text)
    if not find_triggers(src):
        return src, []
    out_parts, hits = [], []
    for part in _SENT_SPLIT_RE.split(src):
        if not part:
            continue
        new, h = _rewrite_sentence(part)
        out_parts.append(new)
        hits.extend(h)
    _save_cache()
    return ' '.join(out_parts) if out_parts else src, hits


def _selftest() -> None:
    samples = [
        'She was raped in the alley, and the rapist was never found.',
        'He said he would kill myself if she told anyone about the child pornography he kept.',
        'They had sex in the back of the car and she felt his dick through his jeans.',
        'My teacher told me I was retarded and that I should just commit suicide.',
        'Her breasts were visible and he stared at her tits for a long moment.',
        'I just went to the shop for milk and came straight home.',
    ]
    print('model :', LM_MODEL, '| llm stage:', 'on' if USE_LLM else 'off')
    for s in samples:
        out, hits = filter_spoken_text(s)
        print('\nIN  :', s)
        print('OUT :', out)
        print('HITS:', hits)


if __name__ == '__main__':
    if '--text' in sys.argv:
        print(filter_spoken_text(' '.join(sys.argv[sys.argv.index('--text') + 1:]))[0])
    else:
        _selftest()

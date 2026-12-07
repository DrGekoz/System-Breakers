"""Canonical Deleted Reddit Stories TTS normalization and sentence chunking."""
import re

_QUOTE_RE = re.compile(r'“([^”]+)”|"([^"]+)"|‘([^’]+)’')


def extract_quote_spans(text: str) -> list[dict]:
    """Extract paired quoted spans while excluding apostrophes inside words."""
    spans=[]; i=0; n=len(text)
    while i<n:
        ch=text[i]
        if ch in ('"','“','‘'):
            close = {'"': '"', '\u201c': '\u201d', '\u2018': '\u2019'}[ch]
            if ch=='"' and i>0 and (text[i-1].isalnum() or text[i-1]=='_'):
                i+=1; continue
            j=i+1
            while j<n:
                if text[j]=='\\' and j+1<n:
                    j+=2; continue
                if text[j]==close and not (ch=='"' and j+1<n and (text[j+1].isalnum() or text[j+1]=='_')):
                    body=text[i+1:j]
                    if body.strip(): spans.append({'start':i,'end':j+1,'text':body,'quote':ch})
                    i=j+1; break
                j+=1
            else: i+=1
        elif ch=="'":
            if i>0 and (text[i-1].isalnum() or text[i-1]=='_'):
                i+=1; continue
            j=i+1
            while j<n:
                if text[j]=="'":
                    if j>0 and j+1<n and text[j-1].isalnum() and (text[j+1].isalnum() or text[j+1]=='_'):
                        j+=1; continue
                    if j+1<n and (text[j+1].isalnum() or text[j+1]=='_'):
                        j+=1; continue
                    body=text[i+1:j]
                    if body.strip() and any(c.isalnum() for c in body):
                        spans.append({'start':i,'end':j+1,'text':body,'quote':"'"})
                    i=j+1; break
                j+=1
            else: i+=1
        else: i+=1
    return spans

_SENTENCE_RE = re.compile(r'.+', re.S)

# Spoken-word safety filter: policy-trigger vocabulary is spoken as letter-words
# ("rape" -> "r word") instead of being cut. TTS input only; cards/source stay verbatim.
try:
    from tts_safety_filter import filter_spoken_text as _safety_filter
except Exception:  # script run from another cwd
    import sys as _sys
    _sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
    from tts_safety_filter import filter_spoken_text as _safety_filter
_HONORIFICS = [(re.compile(r'\bMr\.(?=\s+[A-Z])'), 'mister'), (re.compile(r'\bDr\.(?=\s+[A-Z])'), 'doctor'), (re.compile(r'\bMs\.(?=\s+[A-Z])'), 'miz'), (re.compile(r'\bMrs\.(?=\s+[A-Z])'), 'missus')]

# Populated by normalize_tts_text() with the exact safety-rule hits from the last call,
# so an episode manifest can record what the spoken-word filter changed.
LAST_SAFETY_HITS: list[str] = []
_MONTHS = r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
_YEAR_RE = re.compile(r'\b(1[5-9]\d{2}|20\d{2})\b')
_TIME_RE = re.compile(r'\b(\d{1,2}):(\d{2})\s*(a\.?m\.?|p\.?m\.?)\b', re.I)
_STUTTER_RE = re.compile(r"\b([A-Za-z])-\1(?=[A-Za-z])", re.I)
_STUTTER_SOUNDS = {'w':'wuh','i':'eye','s':'ess','t':'tee','a':'ay','b':'bee','d':'dee','f':'eff','g':'gee','h':'aitch','j':'jay','k':'kay','l':'ell','m':'em','n':'en','o':'oh','p':'pee','q':'cue','r':'ar','u':'you','v':'vee','x':'ex','y':'why','z':'zee'}
_REDDIT_LINK_RE = re.compile(r"(?:here\s+is\s+)?the\s+link\s+to\s+(?:the\s+)?(?:previous|original)\s+post\s*:?\s*https?://\S*", re.I)
_MARKDOWN_EMPHASIS_RE = re.compile(
    r"(?<!\w)(\*{1,3}|_{1,3})([^*_\n]+?)\1(?!\w)")


def _strip_spoken_emphasis(text: str, rules: list[str]) -> str:
    """Unwrap Markdown emphasis while preserving all words in spoken text."""

    try:
        import sound_meta as _sound_meta
        marker_words = (getattr(_sound_meta, "_ONOMATOPOEIA", set())
                        | getattr(_sound_meta, "_VOCAL_WORDS", set()))
    except Exception:
        marker_words = set()

    def unwrap(match):
        inner = match.group(2).strip()
        tokens = re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", inner.casefold())
        if any(token in marker_words for token in tokens):
            return match.group(0)
        rules.append("markdown_emphasis")
        return inner

    return _MARKDOWN_EMPHASIS_RE.sub(unwrap, text)

_ONES = ['zero','one','two','three','four','five','six','seven','eight','nine','ten','eleven','twelve','thirteen','fourteen','fifteen','sixteen','seventeen','eighteen','nineteen']
_TENS = ['', '', 'twenty','thirty','forty','fifty','sixty','seventy','eighty','ninety']

def _under_100(n):
    return _ONES[n] if n < 20 else _TENS[n//10] + ((' ' + _ONES[n%10]) if n%10 else '')

def _year_words(y):
    if y < 1000: return str(y)
    if y % 100 == 0:
        if y == 2000: return 'two thousand'
        return _under_100(y // 100) + ' hundred'
    if 2000 <= y <= 2009: return 'two thousand' + ((' and ' + _under_100(y % 100)) if y % 100 else '')
    if 2010 <= y <= 2099: return _under_100(y // 100) + ' ' + _under_100(y % 100)
    return _under_100(y // 100) + ' ' + _under_100(y % 100)

_STRAIGHTEN = (
    # Curly quotes/apostrophes -> straight, so one glyph style reaches the cards.
    ('\u2018', "'"), ('\u2019', "'"), ('\u201a', "'"), ('\u201b', "'"),
    # Curly double quotes -> straight double quote.
    ('\u201c', '"'), ('\u201d', '"'), ('\u201e', '"'), ('\u201f', '"'),
    # Other lookalikes that render as garbage in the card font.
    ('\u2032', "'"), ('\u2033', '"'), ('\u00b4', "'"), ('\u02b9', "'"),
    ('\u02ba', '"'), ('\u02bb', "'"), ('\u00ab', '"'), ('\u00bb', '"'),
    ('\u2039', "'"), ('\u203a', "'"),
)


def normalize_typography(text: str, rules: list | None = None) -> str:
    """Make every quote/apostrophe glyph the SAME character, then collapse runs.

    Reddit authors paste text that mixes curly and straight quotes in the same
    paragraph. `normalize_tts_text` straightened only the SINGLE quotes, so a card
    could carry both a straight `"` and a curly `"` - which is exactly the "jenky
    quotation marks" look on EP20's cards. Normalising BOTH directions here fixes
    the cards, the captions and the SRT in one place, because all three read the
    sidecar this function produces.

    The pairing rule (open/close alternation) is intentionally NOT applied: story
    text quotes things that themselves contain quotes, and forcing alternation
    mangles those. Every glyph simply becomes a straight quote, and the renderer
    draws one consistent mark.
    """
    for src, dst in _STRAIGHTEN:
        if src in text:
            text = text.replace(src, dst)
            if rules is not None:
                rules.append('typography')
    # Collapse runs of the same quote char; a doubled quote is a typo, not emphasis.
    new = re.sub(r'"("+)', r'"', text)
    new = re.sub(r"'('+)", r"'", new)
    if new != text and rules is not None:
        rules.append('typography')
    return re.sub(r'\s+', ' ', new).strip()


def _layout_and_safety_only(text: str, rules: list[str]) -> tuple[str, list[str]]:
    text = _strip_spoken_emphasis(text, rules)
    text, safety_hits = _safety_filter(text)
    if safety_hits:
        rules.append('safety_words')
        LAST_SAFETY_HITS = safety_hits
    text = normalize_typography(text, rules)
    return text or "You can find the original post linked in the description.", rules


def _normalize_intentional_stutters(text: str) -> str:
    """Rewrite repeated-letter author stutters as sound + clean word."""
    return re.sub(r'\b([A-Za-z])(?:-\1)+([A-Za-z]\w*)',
                  lambda m: _STUTTER_SOUNDS.get(m.group(1).lower(),m.group(1))+'-'+m.group(2),
                  text, flags=re.I)


def normalize_tts_text(text: str, spoken: bool = True) -> tuple[str, list[str]]:
    """Normalize voice text and preserve the exact source wording for display.

    Spoken output deterministically expands honorifics, contextual years/time,
    mom-to-mum spelling and author-marked stutters. Tests exercise these rules.
    """
    global LAST_SAFETY_HITS
    LAST_SAFETY_HITS = []
    rules = []
    # Some older comment manifests accidentally persisted the two-character
    # escape ``\\n`` instead of a real line break.  Treat those escapes as
    # layout before punctuation/word normalization; otherwise PocketTTS and
    # Whisper see a literal ``n`` token that is absent from the visible card.
    text = str(text).replace('\\r\\n', '\n').replace('\\n', '\n').replace('\\r', '\n')
    text = text.replace('\u2014', '. ')
    if '\n' in text:
        rules.append('escaped_linebreaks')
    text, n = _REDDIT_LINK_RE.subn('', text)
    text, n2 = re.subn(r'https?://\S+', '', text, flags=re.I)
    if n or n2: rules.append('reddit_links_removed')
    if not spoken:
        text = normalize_typography(text, rules)
        return (text or "You can find the original post linked in the description."), rules
    # The mandatory source-audio rules below override the historical environment flag.
    # Never bypass deterministic normalization in production: Higgs cannot infer whether
    # a digit string is a year or clock without context, nor how an intentional stutter
    # should sound. The build receipt records each rule that actually changes text.
    text = _strip_spoken_emphasis(text, rules)
    before_honorifics = text
    text = re.sub(r'\b(?i:Mr|Dr|Ms|Mrs)\.(?=\s+[A-Z])', lambda m: {'mr':'mister','dr':'doctor','ms':'miz','mrs':'missus'}[m.group(0)[:-1].lower()], text)
    if text != before_honorifics: rules.append('honorifics')
    before_clock = text
    text, n = re.subn(r'(?i)\b(\d{1,2}):(\d{2})\s*(a\.?m\.?|p\.?m\.?)\b', lambda m: f'{int(m.group(1))} ' + ('oh ' + _under_100(int(m.group(2)[1:])) if m.group(2).startswith('0') else _under_100(int(m.group(2)))) + ' ' + re.sub('[.]', '', m.group(3)).lower(), text)
    if n: rules.append('clock_time')
    if text != before_clock: rules.append('clock_zero')
    before_year = text
    text = re.sub(r'(?<!\w)(\d{4})(?!\w)', lambda m: _year_words(int(m.group(1))) if 1500<=int(m.group(1))<=2099 and ((re.search(r'\b(?:year|dated?|in|since|born|published|posted|from|on)\b|'+_MONTHS,text[max(0,m.start()-30):m.end()+30].lower())) or re.match(r'\s*(?:st|nd|rd|th)\b', text[m.end():], re.I)) else m.group(1), text)
    if text != before_year: rules.append('context_years')
    before_mom = text
    text = re.sub(r'\bmom\b', 'mum', text, flags=re.I)
    if text != before_mom: rules.append('mom_to_mum')
    text, stutters = re.subn(r'(?i)(?<!\w)([A-Za-z])-(?:\1-)*([A-Za-z]\w*)', lambda m: _STUTTER_SOUNDS.get(m.group(1).lower(),m.group(1))+'-'+m.group(2) if m.group(1).casefold()==m.group(2)[0].casefold() else m.group(0), text)
    if stutters: rules.append('intentional_stutters')
    text, safety_hits = _safety_filter(text)
    if safety_hits:
        rules.append('safety_words')
        LAST_SAFETY_HITS = safety_hits
    text, n = _ORDINAL_RE.subn(lambda m: _ORDINALS.get(int(m.group(1)), m.group(0)), text)
    if n: rules.append('ordinal_dates')
    text, n = re.subn(r'\b[Hh][Mm]{3,}\b', 'hmmm', text)
    if n: rules.append('prolonged_hum')
    text = re.sub(r"[‘’]", "'", text)
    text = re.sub(r"'{2,}", "'", text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text, rules

MAX_TTS_CHUNK_CHARS = 320

# Paragraph-level synthesis: one TTS call per paragraph (not per sentence).
# A paragraph is capped so a single generation stays manageable; anything longer
# is split on paragraph/word boundaries into additional paragraph chunks.
MAX_TTS_PARAGRAPH_CHARS = int(__import__('os').environ.get('DRS_TTS_PARA_CHARS', '700'))

# Mandatory voice pronunciation rewrites. DRS_TTS_PRONUNCIATION_RULES is retained
# only as a compatibility variable; it cannot disable the production rules.
_PRONUNCIATION_RULES = True

_ORDINAL_RE = re.compile(r'\b(\d{1,2})(?:st|nd|rd|th)\b', re.I)
_ORDINALS = {
    1: 'first', 2: 'second', 3: 'third', 4: 'fourth', 5: 'fifth', 6: 'sixth',
    7: 'seventh', 8: 'eighth', 9: 'ninth', 10: 'tenth', 11: 'eleventh',
    12: 'twelfth', 13: 'thirteenth', 14: 'fourteenth', 15: 'fifteenth',
    16: 'sixteenth', 17: 'seventeenth', 18: 'eighteenth', 19: 'nineteenth',
    20: 'twentieth', 21: 'twenty-first', 22: 'twenty-second', 23: 'twenty-third',
    24: 'twenty-fourth', 25: 'twenty-fifth', 26: 'twenty-sixth',
    27: 'twenty-seventh', 28: 'twenty-eighth', 29: 'twenty-ninth',
    30: 'thirtieth', 31: 'thirty-first',
}


def _cap_chunk(chunk: str, limit: int = MAX_TTS_CHUNK_CHARS) -> list[str]:
    """Split a punctuation-free wall of text into speakable chunks.

    A post written without sentence-final punctuation produces ONE chunk here,
    which becomes a single un-listenable TTS clip and a card that no font size
    can fit ("card overflow story N, group M; splitting failed"). Break on
    commas or semicolons when possible, otherwise on word boundaries.
    """
    if len(chunk) <= limit:
        return [chunk]
    out: list[str] = []
    remaining = chunk
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = max(window.rfind(", "), window.rfind("; "), window.rfind(" - "))
        if cut < limit // 2:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = limit
        piece = remaining[:cut].strip(" ,;-")
        if piece and piece[-1] not in ".!?":
            piece += "."
        out.append(piece)
        remaining = remaining[cut:].strip(" ,;-")
    if remaining:
        out.append(remaining)
    return [c for c in out if c]


def split_tts_sentences(text: str) -> list[str]:
    text, _ = normalize_tts_text(text)
    # Quoted speech is always its own TTS chunk. Remove quote marks for speech,
    # but retain ?/! immediately following a closing quote on that quote chunk.
    chunks=[]; pos=0
    for m in _QUOTE_RE.finditer(text):
        prefix=text[pos:m.start()].strip()
        if prefix: chunks.extend(_plain_sentences(prefix))
        spoken=next((x for x in m.groups() if x is not None), '').strip()
        end=m.end(); punct=''
        while end<len(text) and text[end] in '?!': punct+=text[end]; end+=1
        chunks.append((spoken+punct).strip())
        pos=end
    tail=text[pos:].strip()
    if tail: chunks.extend(_plain_sentences(tail))
    cleaned = [re.sub(r'\s+', ' ', c).strip(' "“”‘’') for c in chunks if c.strip()]
    capped: list[str] = []
    for chunk in cleaned:
        capped.extend(_cap_chunk(chunk))
    return capped

def split_tts_paragraphs(text: str, spoken: bool = True) -> list[str]:
    """Split narration into PARAGRAPH-sized TTS units (one call per paragraph).

    Paragraph-first: blank-line separated blocks are the primary unit. When a
    transcript arrives as one undivided wall of text, sentences are regrouped
    into paragraph-sized blocks. Anything still over MAX_TTS_PARAGRAPH_CHARS is
    capped on sentence/word boundaries.

    Pass spoken=False to keep the author's own wording (layout normalised, no
    pronunciation rewrites). On-screen cards MUST use that: the spoken form
    expands dates and numbers, and a card reading "Post from January
    twenty-third, two thousand and eleven" instead of the post's actual "Post
    from January 23rd, 2011" is a defect, not a feature. Both modes normalise
    layout identically, so block boundaries - and therefore card-to-audio
    alignment - are the same either way.
    """
    text, _ = normalize_tts_text(text, spoken=spoken)
    blocks = [b.strip() for b in re.split(r'\n\s*\n', text) if b.strip()]

    # No blank lines in the source: regroup sentences into paragraphs.
    if len(blocks) <= 1:
        flat = re.sub(r'\s+', ' ', text).strip()
        sents = _plain_sentences(flat)
        blocks, cur = [], ''
        for s in sents:
            if cur and len(cur) + len(s) + 1 > MAX_TTS_PARAGRAPH_CHARS:
                blocks.append(cur)
                cur = s
            else:
                cur = (cur + ' ' + s).strip()
        if cur:
            blocks.append(cur)

    out: list[str] = []
    for block in blocks:
        block = re.sub(r'\s+', ' ', block).strip()
        if not block:
            continue
        if len(block) <= MAX_TTS_PARAGRAPH_CHARS:
            out.append(block)
            continue
        # Over-long paragraph: split on sentence boundaries first, then words.
        sents = _plain_sentences(block)
        cur = ''
        for s in sents:
            if cur and len(cur) + len(s) + 1 > MAX_TTS_PARAGRAPH_CHARS:
                out.append(cur)
                cur = s
            else:
                cur = (cur + ' ' + s).strip()
        if cur:
            if len(cur) > MAX_TTS_PARAGRAPH_CHARS:
                out.extend(_cap_chunk(cur, MAX_TTS_PARAGRAPH_CHARS))
            else:
                out.append(cur)
    return [c for c in out if c.strip()]


def _plain_sentences(text: str) -> list[str]:
    text = re.sub(r'\s+', ' ', text).strip()
    out=[]; start=0; i=0; n=len(text)
    while i<n:
        if text[i] in '.!?':
            j=i
            while j<n and text[j] in '.!?': j+=1
            while j<n and text[j] in '"”’\')]}': j+=1
            if j==n or text[j].isspace():
                chunk=text[start:j].strip()
                if chunk: out.append(chunk)
                while j<n and text[j].isspace(): j+=1
                start=j; i=j; continue
            i=j; continue
        i+=1
    tail=text[start:].strip()
    if tail: out.append(tail)
    return out

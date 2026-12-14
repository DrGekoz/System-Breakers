#!/usr/bin/env python3
"""Deep Space Social Club long-form music pipeline.

Contract:
- LLM planning completes before music generation starts.
- Suno generations are strictly sequential and instrumental.
- Every track stores its exact prompt/settings for deterministic regeneration.
- Review/regeneration overwrites the selected WAV using the stored settings.
"""
from __future__ import annotations
import argparse, json, os, random, re, shutil, socket, struct, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request, wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from episode_contract import ensure_episode, load_episode, save_episode

ROOT = Path(__file__).resolve().parent
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
from local_llm import text as _local_llm_text
# Load project-local secrets/config without requiring python-dotenv.
_ENV_FILE = ROOT / '.env'
if _ENV_FILE.is_file():
    for _line in _ENV_FILE.read_text(encoding='utf-8').splitlines():
        _line = _line.strip()
        if _line and not _line.startswith('#') and '=' in _line:
            _key, _value = _line.split('=', 1)
            os.environ.setdefault(_key.strip(), _value.strip().strip(chr(34) + chr(39)))
SUNO_API_KEY = os.environ.get('SUNO_API_KEY','')
SUNO_BASE = os.environ.get('SUNO_API_BASE','https://api.sunoapi.org/api/v1')
SUNO_MODEL = {'suno-v4.5all':'V4_5ALL','suno-v5':'V5'}.get(os.environ.get('DSSC_MUSIC_MODEL','suno-v4.5all'),'V4_5ALL')
ARIA = Path(os.environ.get("ARIA_EXE", r"F:/aaaaaVIBECODING/aria/aria.exe"))
ARIA_SERVER_EXE = Path(os.environ.get("ARIA_SERVER_EXE", r"F:/aaaaaVIBECODING/aria/aria-server-q8.exe"))
MODEL = Path(os.environ.get("ARIA_MODEL", r"F:/aaaaaVIBECODING/aria/models/medium"))
LOCK = ROOT / ".aria_gpu.lock"
_aria_server_process = None

def ensure_aria_server(server):
    """Start the resident server when absent, then wait until its port accepts."""
    global _aria_server_process
    parsed=urllib.parse.urlparse(server)
    host=parsed.hostname or '127.0.0.1'; port=parsed.port or 8321
    def accepts():
        try:
            with socket.create_connection((host,port),timeout=1): return True
        except OSError: return False
    if accepts(): return
    if os.getenv('ARIA_AUTOSTART_SERVER','1')!='1':
        raise RuntimeError(f'Aria resident server unavailable at {server} (autostart disabled)')
    if not ARIA_SERVER_EXE.is_file(): raise FileNotFoundError(f'Aria server executable missing: {ARIA_SERVER_EXE}')
    if not MODEL.is_dir(): raise FileNotFoundError(f'Aria model directory missing: {MODEL}')
    log(f'[ARIA] resident server absent; starting {ARIA_SERVER_EXE.name}')
    _aria_server_process=subprocess.Popen([str(ARIA_SERVER_EXE),'-m',str(MODEL),'--port',str(port),'--device',os.getenv('ARIA_DEVICE','cuda')],cwd=str(ARIA_SERVER_EXE.parent),stdout=subprocess.DEVNULL,stderr=subprocess.STDOUT)
    deadline=time.time()+60
    while time.time()<deadline:
        if _aria_server_process.poll() is not None:
            raise RuntimeError(f'Aria resident server exited during startup (code {_aria_server_process.returncode})')
        if accepts():
            log(f'[ARIA] resident server listening on {host}:{port}')
            return
        time.sleep(1)
    raise TimeoutError(f'Aria resident server did not listen on {server} within 60s')

PROFILES = {
    "jazz-hop": {"bpm":"78-96", "prompt":"jazz-hop genre mash, dusty boom-bap drums, swung pocket, warm upright bass, Rhodes and electric piano chords, smoky late-night jazz club atmosphere, tasteful saxophone flourishes, chopped jazz textures, cosmic nocturnal groove"},
    "retro-jazz": {"bpm":"88-112", "prompt":"retro-jazz fusion, late-1960s and 1970s electric jazz colours, Fender Rhodes, warm electric bass, tight live drums, modal harmony, tape saturation, nocturnal space-lounge groove"},
    "lo-fi-jazz": {"bpm":"72-96", "prompt":"lo-fi jazz, dusty swung drums, intimate upright bass, mellow Rhodes, brushed percussion, soft tape hiss, imperfect sample texture, late-night study lounge floating through space"},
    "jazz-funk": {"bpm":"96-116", "prompt":"jazz-funk, syncopated bass guitar, crisp live drums, clavinet and Rhodes, brass stabs, cosmic dancefloor energy, tight pocket and sophisticated harmony"},
    "nu-jazz": {"bpm":"98-120", "prompt":"nu-jazz, modern broken beat, organic jazz harmony fused with electronic bass and detailed percussion, atmospheric synth layers, futuristic midnight club"},
    "jazz-house": {"bpm":"112-124", "prompt":"jazz-house, four-on-the-floor drums, soulful jazz piano and Rhodes, walking bass motifs, tasteful horn phrases, deep elegant cosmic club energy"},
    "acid-jazz": {"bpm":"98-118", "prompt":"acid jazz, funky syncopated bass, Hammond organ, live breakbeat drums, Rhodes chords, expressive saxophone, 1990s underground club character and cosmic night-drive mood"},
    "jazztronica": {"bpm":"92-120", "prompt":"jazztronica, cinematic electronic production fused with intricate jazz harmony, glitch-detail percussion, upright bass, Rhodes, modular synth atmosphere, expansive interstellar night transmission"},
    "psyhouse": {"bpm":"122-126", "prompt":"hypnotic psyhouse, rolling bass, psychedelic arpeggios, tight four-on-the-floor drums, deep cosmic atmosphere"},
    "space-house": {"bpm":"116-124", "prompt":"retro space house, futuristic bass, warm analogue synths, cosmic pads, sleek nocturnal groove"},
    "progressive-house": {"bpm":"120-126", "prompt":"progressive house, immediate driving four-on-the-floor beat, kick and bass established within 30 seconds, evolving melodic layers, emotional chord movement, pumping club energy, beatless breakdowns max 7 seconds"},
    "psychedelic-progressive": {"bpm":"122-128", "prompt":"psychedelic progressive house, driving four-on-the-floor beat enters within 30 seconds, locked kick and bass pulse, hypnotic percussion, expansive melodic synth journey, pumping energy, beatless breakdowns max 7 seconds"},
    "cosmic-disco": {"bpm":"108-120", "prompt":"cosmic disco, funky bass, analogue strings, four-on-the-floor drums, retro space lounge, joyful night drive"},
    "retro-space-funk": {"bpm":"100-116", "prompt":"retro space funk, analogue drum machine, warm slap bass, talkbox-like synth texture, cosmic lounge groove"},
    "acid-space-house": {"bpm":"118-126", "prompt":"acid space house, resonant acid bass, psychedelic modulation, punchy house drums, dark neon orbital club"},
    "ambient-house": {"bpm":"95-115", "prompt":"ambient house, soft pulse, spacious pads, weightless bass, meditative cosmic atmosphere, slow orbit"},
    "hypnotic-space-techno": {"bpm":"120-130", "prompt":"hypnotic space techno, minimal repeating groove, deep sub bass, subtle modulation, monolithic night transmission"},
    "balearic-cosmic": {"bpm":"108-118", "prompt":"balearic cosmic house, organic percussion, warm bass, airy pads, sunset planet lounge, relaxed and transportive"},
    "psychedelic-nu-disco": {"bpm":"112-122", "prompt":"psychedelic nu-disco, funky bass, warped synths, disco rhythm, surreal neon space lounge"},
    "deep-space-breakbeat": {"bpm":"110-124", "prompt":"deep space breakbeat, swung broken drums, deep bass, retro-futurist synths, cinematic orbital groove"},
    "drum-and-bass": {"bpm":"165-176", "prompt":"drum and bass, intricate high-tempo breakbeats, rolling sub bass, intelligent liquid melodic detail, atmospheric pads, futuristic night transmission, tightly controlled low end"},
    "super-minimal-deep-tech-house": {"bpm":"122-128", "prompt":"super minimal deep tech house, ultra-stripped four-on-the-floor drums, deep rolling bass, precise micro-percussion, tight shuffle, sparse hypnotic arrangement, subtle automation and clean punchy club mix"},
    "non-stop-beat": {"bpm":"118-132", "prompt":"non-stop beat, uninterrupted continuous dancefloor pulse, locked kick and percussion, seamless forward motion, evolving bass and texture, no silent breakdowns or stop-start drops, hypnotic long-form club mix"},
    "synthwave": {"bpm":"84", "prompt":"Dark synthwave, mid-tempo 1980s-inspired nocturnal electronic instrumental at 84 BPM. Minor tonality, moody and melancholic, with a driving analogue synth bassline, gated-reverb snare, punchy drum-machine groove, brooding retro synth pads, shadowy arpeggios, cinematic tension, neon-after-midnight atmosphere, and restrained lead melodies. Instrumental only, no vocals. Preserve this harmonic structure in whatever key the song uses: minor tonality; verse progression i - VII - VI - iv, equivalent to Am - G/B - F - Dm in A minor; chorus progression VI - VII - v, equivalent to F - G - Em in A minor. Transpose the chord names to the selected key rather than changing the progression or mode."},
    "night-drive-synthwave": {"bpm":"84", "prompt":"Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v)."},
    "retro-synthwave": {"bpm":"84", "prompt":"Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v)."},

    "progressive-synthwave": {"bpm":"84", "prompt":"Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v)."},
    "deep-progressive-synthwave": {"bpm":"84", "prompt":"Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v)."},
    "deep-synthwave": {"bpm":"84", "prompt":"Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v)."},
}

MUSIC_TEMPLATES = {
    'jazz-hop': 'A warm jazz-hop instrumental featuring a smooth Fender Rhodes piano playing neo-soul chord progressions, a dusty boom-bap drum break with vinyl crackle, a relaxed tenor saxophone motif, and a deep upright bass. Mellow and nostalgic atmosphere, sidechain compression, 85 BPM, key of C minor.',
    'retro-jazz': '1950s bebop swing instrumental recorded on vintage ribbon microphones. Features an acoustic grand piano, walking double bass, light brushed snare drum rhythms, and a warm, expressive tenor sax solo. Studio room reverb, tape saturation, 140 BPM, key of F major.',
    'lo-fi-jazz': 'Late-night lo-fi jazz beat featuring a warm electric piano, muted trumpet lead, cassette tape hiss, and a subtle vinyl pop. Driven by a lazy kick drum, crisp vinyl snare, and warm sub-bass. Relaxed and reflective mood, 75 BPM, key of E-flat major.',
    'jazz-funk': '1970s jazz-funk groove featuring a punchy slap bassline, tight clavinet riffs, dynamic wah-wah rhythm guitar, a vibrant brass section, and active Hammond B3 organ fills. High energy, syncopated drums, studio mix, 115 BPM, key of D minor.',
    'nu-jazz': 'Modern nu-jazz blend with crisp micro-glitch electronics, deep dub basslines, smooth saxophone solos, and atmospheric synth pads. Complex rhythmic percussion, sleek lounge aesthetic, 105 BPM, key of G minor.',
    'jazz-house': 'Upbeat jazz-house track with a 4x4 deep house kick drum, sampled swing brass stabs, bouncy synth bassline, and jazz piano improvisations. Warm chord stabs, high-hat shuffle, vibrant club atmosphere, 124 BPM, key of A minor.',
    'acid-jazz': '90s London acid-jazz groove featuring a driving hypnotic bassline, muted trumpet, rhythm guitar skanks, dynamic live drum breakbeat, and Hammond organ swells. Energetic and soulful, 108 BPM, key of B-flat minor.',
    'jazztronica': 'Futuristic jazztronica composition with intricate micro-percussion, evolving synth arpeggios, expressive solo saxophone melody, and sub-bass infrastructure. Atmospheric spatial reverb, 110 BPM, key of D-flat major.',
    'psyhouse': 'Psychedelic house track featuring a rolling psy-trance bassline, squelching Roland TB-303 acid synths, punchy 4x4 kick, and eerie cosmic vocal stabs. Hypnotic and driving club energy, 126 BPM, key of F-sharp minor.',
    'space-house': 'Ethereal space-house track with wide synth pad chords, cavernous reverb, floating melodies, bouncy bass, and a driving 4x4 house kick. Cosmic, sprawling dance floor vibe, 123 BPM, key of C major.',
    'progressive-house': 'Melodic progressive house track featuring layered building synth arpeggios, sidechained warm chord swells, driving low-end bassline, and crisp percussion layers culminating in an emotional drop. 125 BPM, key of A-flat major.',
    'psychedelic-progressive': 'Psychedelic progressive track with a deep evolving bassline, swirling phaser synth textures, alien sound effects, and dark atmospheric pad layers. Immersive, trippy rave atmosphere, 128 BPM, key of E minor.',
    'cosmic-disco': 'Space-age cosmic disco featuring bouncy 1970s bass, soaring string sections, shiny analog synth leads, hand percussion, and a polished 4x4 disco beat. 118 BPM, key of G major.',
    'retro-space-funk': 'Retro space-funk track with heavy synth bass, vintage 80s analog leads, vocoder vocals, rhythm wah guitar, and a punchy electro drum machine pattern. Galactic and funky, 112 BPM, key of D minor.',
    'acid-space-house': 'Acid space-house track with prominent modular TB-303 squelches, deep cosmic spatial reverb, atmospheric synth pads, and a driving 4x4 kick drum. 124 BPM, key of G minor.',
    'ambient-house': 'Deep ambient house track with lush floating synth pads, subtle 4x4 kick drum, field recordings, warm sub-bass, and gentle electric piano stabs. Relaxed chillout room vibe, 118 BPM, key of F major.',
    'hypnotic-space-techno': 'Minimal hypnotic space-techno featuring deep kick rumbles, cavernous reverb, icy metallic synth stabs, and subtle percussive loops. Dark, expansive warehouse rave atmosphere, 130 BPM, key of B minor.',
    'balearic-cosmic': 'Balearic cosmic track with nylon-string acoustic guitar melodies, warm floating pad chords, slow seaside disco beat, subtle percussion, and deep bass. Sunset Ibiza vibe, 105 BPM, key of D major.',
    'psychedelic-nu-disco': 'Psychedelic nu-disco featuring swirling phaser rhythm guitars, punchy slap bass, trippy synth arpeggios, and a crisp 4x4 disco kick. Vibrant, modern funk production, 120 BPM, key of E-flat major.',
    'deep-space-breakbeat': 'Deep space breakbeat track with syncopated drum breaks, rumbling sub-bass, dark sci-fi textures, and atmospheric space pads. Cinematic and punchy, 132 BPM, key of F minor.',
    'drum-and-bass': 'Liquid drum and bass instrumental featuring fast rolling breaks, smooth synth pads, deep modulated Reese bassline, and warm jazz piano chords. Atmospheric and uplifting, 174 BPM, key of F-sharp minor.',
    'super-minimal-deep-tech-house': 'Super minimal deep tech house track featuring micro-percussion clicks, ultra-deep sub bass, subtle 4x4 kick, and dark skeletal groove. Hypnotic and stripped-back, 122 BPM, key of C minor.',
    'non-stop-beat': 'Continuous non-stop beat driven by relentless drum percussion, heavy synth bassline, subtle hypnotic synth loops, and zero silence gaps. Pure driving momentum, 126 BPM, key of A minor.',
    'synthwave': 'Dark synthwave, mid-tempo 1980s-inspired nocturnal electronic instrumental at 84 BPM. Minor tonality, moody and melancholic, with a driving analogue synth bassline, gated-reverb snare, punchy drum-machine groove, brooding retro synth pads, shadowy arpeggios, cinematic tension, neon-after-midnight atmosphere, and restrained lead melodies. Instrumental only, no vocals. Preserve this harmonic structure in whatever key the song uses: minor tonality; verse progression i - VII - VI - iv, equivalent to Am - G/B - F - Dm in A minor; chorus progression VI - VII - v, equivalent to F - G - Em in A minor. Transpose the chord names to the selected key rather than changing the progression or mode.',
    'night-drive-synthwave': 'Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v).',
    'retro-synthwave': 'Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v).',
    'progressive-synthwave': 'Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v).',
    'deep-progressive-synthwave': 'Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v).',
    'deep-synthwave': 'Mid-tempo 1980s synthwave track, 84 BPM, dark retro-synth production, driving synth bassline, gated reverb snare, atmospheric analog synth pads, moody neon night atmosphere, nostalgic cinematic electronic music, instrumental only, no vocals. A minor (Minor key). Key: A minor (Am). Tonality: Minor (gives it that moody, melancholic nocturnal atmosphere). Main progression (verses): Am G/B F Dm (i VII VI iv). Chorus progression: F G Em (VI VII v).',
}

for _profile_name, _music_template in MUSIC_TEMPLATES.items():
    if _profile_name not in PROFILES:
        raise RuntimeError(f"music template has no profile: {_profile_name}")
    PROFILES[_profile_name]["music_template"] = _music_template


def log(msg): print(msg, flush=True)
def slug(s):
    import hashlib
    clean=''.join(ch.lower() if ch.isalnum() else '-' for ch in str(s)).strip('-')
    digest=hashlib.sha1(str(s).encode('utf-8')).hexdigest()[:10]
    return f'{clean[:68].rstrip("-")}-{digest}'
def load(path): return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
def save(path, data):
    tmp=path.with_suffix(path.suffix+'.tmp'); tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf-8'); os.replace(tmp,path)

def parse_profile(title, genre=None):
    text=re.sub(r"[^a-z0-9]+", " ", f"{genre or ''} {title}".lower()).strip()
    direct=[]
    for order,key in enumerate(PROFILES):
        if key == "synthwave":
            continue
        phrase=key.replace('-', ' ')
        pos=text.find(phrase)
        if pos>=0:
            direct.append((pos,order,key,phrase))
    aliases={
        "jazz hop":"jazz-hop", "jazzhop":"jazz-hop", "retro jazz":"retro-jazz",
        "lofi jazz":"lo-fi-jazz", "lo fi jazz":"lo-fi-jazz", "jazz funk":"jazz-funk",
        "jazz house":"jazz-house", "acid jazz":"acid-jazz", "nu jazz":"nu-jazz",
        "jazz electronica":"jazztronica", "jazz electronic":"jazztronica",
        "night drive":"night-drive-synthwave", "nightdrive":"night-drive-synthwave",
        "retro wave":"retro-synthwave", "retrowave":"retro-synthwave",
        "synth wave":"synthwave",
        "progressive synth":"progressive-synthwave", "deep progressive synth":"deep-progressive-synthwave",
        "deep progressive wave":"deep-progressive-synthwave", "deep synth":"deep-synthwave",
        "drum n bass":"drum-and-bass", "drum and bass":"drum-and-bass", "drum bass":"drum-and-bass",
        "drumnbass":"drum-and-bass", "dnb":"drum-and-bass",
        "super minimal deep tech house":"super-minimal-deep-tech-house",
        "super minimal deep tech":"super-minimal-deep-tech-house",
        "minimal deep tech house":"super-minimal-deep-tech-house",
        "minimal deep tech":"super-minimal-deep-tech-house",
        "minimal tech house":"super-minimal-deep-tech-house",
        "deep tech house":"super-minimal-deep-tech-house",
        "deep tech":"super-minimal-deep-tech-house",
        "non stop beat":"non-stop-beat", "nonstop beat":"non-stop-beat",
        "continuous beat":"non-stop-beat", "uninterrupted beat":"non-stop-beat",
    }
    for order,(phrase,key) in enumerate(aliases.items(),len(PROFILES)):
        pos=text.find(phrase)
        if pos>=0: direct.append((pos,order,key,phrase))
    # A generic synthwave label is useful only when the title has no more
    # specific synthwave/decade profile.
    specific=[x for x in direct if x[2] in {"night-drive-synthwave","retro-synthwave","progressive-synthwave","deep-progressive-synthwave","deep-synthwave"}]
    if not specific and "synthwave" in text:
        direct.append((text.find("synthwave"),len(PROFILES)+100,"synthwave","synthwave"))
    # Prefer the longest matching genre phrase when one is contained by
    # another, e.g. progressive synthwave inside deep progressive synthwave.
    chosen=[]
    for item in sorted(direct,key=lambda x:(x[0],-len(x[3]),x[1])):
        if any(item[3] in other[3] and len(other[3])>len(item[3]) and other[2]!=item[2] for other in direct):
            continue
        if item[2] not in {x[2] for x in chosen}: chosen.append(item)
    return [x[2] for x in chosen] or ["space-house"]


def templates_for_profiles(profiles):
    names=list(dict.fromkeys(str(x) for x in profiles))
    unknown=[x for x in names if x not in PROFILES]
    if unknown: raise KeyError(f"unknown genre profile(s): {', '.join(unknown)}")
    return {name:PROFILES[name]["music_template"] for name in names}


VARIATION_CUES=(
    {"energy_phase":"opening drive", "arrangement_focus":"establish the main groove immediately and add layers without removing the beat", "rhythmic_focus":"firm kick, bass and percussion locked from the opening", "lead_focus":"short motif introduced over the established groove", "texture_focus":"clear space around the groove without weakening the low end"},
    {"energy_phase":"cruising drive", "arrangement_focus":"add a second counterline while keeping the beat continuously active", "rhythmic_focus":"syncopation and changed hat pattern over an unbroken kick and bass pulse", "lead_focus":"sequencer motif answered by a contrasting timbre", "texture_focus":"soft tape movement and controlled stereo motion"},
    {"energy_phase":"brief reset", "arrangement_focus":"reduce layers for a brief contrast of no more than 7 seconds, then restore the full groove", "rhythmic_focus":"kick and bass remain active; if beatless, keep it under 7 seconds", "lead_focus":"minimal melodic fragment over the returning beat", "texture_focus":"darker filtering without empty space"},
    {"energy_phase":"late-set lift", "arrangement_focus":"patiently build toward the strongest instrumental statement", "rhythmic_focus":"firm kick foundation with more active percussion", "lead_focus":"evolved version of the set motif at a higher register", "texture_focus":"brightened upper air without harshness"},
    {"energy_phase":"night transmission peak", "arrangement_focus":"fullest layered arrangement with a clear release and outro", "rhythmic_focus":"most confident groove variation of the track", "lead_focus":"memorable but instrumental climax", "texture_focus":"wide polished stereo image with headroom"},
    {"energy_phase":"return to orbit", "arrangement_focus":"resolve energy while leaving an open-ended tail for mixing", "rhythmic_focus":"simplify the drum language for a clean blend", "lead_focus":"echo the core idea in a restrained form", "texture_focus":"warm diffuse ambience and gentle decay"},
)


# Camelot-compatible minor-key cycle. Successive tracks move around the wheel
# without repeating the previous key, keeping transitions harmonically mixable.
CAMELOT_MINOR_KEYS=(('1A','A-flat minor'),('2A','E-flat minor'),('3A','B-flat minor'),('4A','F minor'),('5A','C minor'),('6A','G minor'),('7A','D minor'),('8A','A minor'),('9A','E minor'),('10A','B minor'),('11A','F-sharp minor'),('12A','C-sharp minor'))

def _bpm_bounds(value):
    nums=[int(x) for x in re.findall(r'\\d+',str(value))]
    return ((nums[0],nums[-1]) if len(nums)>1 else (nums[0],nums[0])) if nums else (84,84)

def _track_tempo_and_key(index, profiles, previous_bpm, previous_camelot, rng):
    lo,hi=_bpm_bounds(PROFILES[profiles[0]]['bpm'])
    if index==1:
        bpm=(lo+hi)//2; wheel_index=7
    else:
        shift=rng.uniform(0.01,0.15); direction=-1 if rng.random()<0.5 else 1
        bpm=max(1,round(previous_bpm*(1+direction*shift)))
        previous_index=next(i for i,x in enumerate(CAMELOT_MINOR_KEYS) if x[0]==previous_camelot)
        wheel_index=(previous_index + (1 if direction>0 else -1)) % len(CAMELOT_MINOR_KEYS)
    camelot,key=CAMELOT_MINOR_KEYS[wheel_index]
    return bpm,camelot,key


def _models_url(chat_url):
    base=chat_url.split('/v1/chat/completions',1)[0].rstrip('/')
    return base+'/v1/models'


def _discover_llm_model():
    configured=os.getenv('DSSC_LLM_MODEL') or os.getenv('LLM_MODEL')
    if configured: return configured
    chat_url=os.getenv('DSSC_LM_URL','http://127.0.0.1:8081/v1/chat/completions')
    try:
        req=urllib.request.Request(_models_url(chat_url),headers={'Accept':'application/json'})
        with urllib.request.urlopen(req,timeout=8) as response:
            data=json.loads(response.read().decode('utf-8'))
        models=[str(x.get('id')) for x in data.get('data',[]) if x.get('id')]
        preferred=[x.strip() for x in os.getenv('DSSC_PREFERRED_MODELS','llama-3.2-3b-instruct-uncensored,bonsai-27b-q1_0').split(',') if x.strip()]
        for name in preferred:
            if name in models: return name
        if models: return models[0]
    except Exception as exc:
        raise RuntimeError(f"DSSC LLM model discovery failed: {exc}") from exc
    raise RuntimeError('DSSC LLM returned no loaded models; set DSSC_LLM_MODEL explicitly')


def _content_text(value):
    if isinstance(value,str): return value
    if isinstance(value,list):
        return ''.join(item.get('text','') if isinstance(item,dict) else str(item) for item in value)
    return str(value or '')


def _clean_final_prompt(raw):
    text=_content_text(raw).strip()
    if text.startswith('```'):
        text=text.split('\n',1)[1] if '\n' in text else text[3:]
        if text.rstrip().endswith('```'): text=text.rstrip()[:-3].rstrip()
    try:
        decoded=json.loads(text)
        if isinstance(decoded,dict): text=_content_text(decoded.get('final_prompt') or decoded.get('music_prompt') or decoded.get('prompt') or '')
    except json.JSONDecodeError:
        pass
    text=text.strip().strip('"').strip()
    if not text: raise RuntimeError('DSSC LLM returned an empty final music prompt')
    if len(text)>3000: raise RuntimeError(f'DSSC LLM final music prompt is too long ({len(text)} chars)')
    return text


def _codex_llm_call(payload):
    """DSSC planning always uses Codex CLI with the requested model."""
    # Track names use the same callback as music prompts, but need a separate
    # contract. Previously this wrapper always asked for a full music prompt,
    # so the name validator received the entire prompt and aborted planning.
    name_request='track name' in str(payload.get('instructions','')).lower()
    template_lines='\n'.join(f'- {name}: {template}' for name,template in payload['templates'].items())
    variation_lines='\n'.join(f'- {key}: {value}' for key,value in payload['variation'].items())
    intro=("You are naming one track for Deep Space Social Club. Return only a short, memorable 2-7 word instrumental track name, with no punctuation, explanation, numbering, or genre prompt. Base it on the episode title and track details.\n" if name_request else "You are the final music-prompt arranger for Deep Space Social Club. Return only the final instrumental music prompt, no markdown or JSON. Combine all supplied genre templates coherently, obey the exact title genre, avoid recent prompts, and include no lyrics, vocals, singing, or spoken words.\n")
    prompt=(intro
            +f"EPISODE TITLE: {payload['title']}\nGENRES: {', '.join(payload['selected_profiles'])}\n"
            +f"TEMPLATES:\n{template_lines}\nTRACK: {json.dumps(payload['track'],ensure_ascii=False)}\n"
            +f"VARIATION:\n{variation_lines}\nRECENT TO AVOID: {payload.get('recent_final_prompts',[])}")
    cmd=['codex.cmd','exec','--skip-git-repo-check','-c','model="gpt-5.6-luna"']
    try:
        r=subprocess.run(cmd,input=prompt,text=True,capture_output=True,cwd=str(ROOT),timeout=420,shell=True)
    except Exception as exc: raise RuntimeError(f'DSSC Codex planning failed: {exc}') from exc
    if r.returncode: raise RuntimeError(f'DSSC Codex planning failed: {(r.stderr or r.stdout)[-2000:]}')
    return _clean_final_prompt(r.stdout)


def _local_llm_call(payload):
    system=("You are the final music-prompt arranger for Deep Space Social Club. "
            "Combine every supplied genre template into one coherent instrumental "
            "music-generation prompt. Preserve the identity of each genre without "
            "creating a list of disconnected genres. Follow the track-specific "
            "variation cue and avoid repeating the recent prompts. Do not name "
            "artists, songs or brands. Return only the final prompt as plain text, "
            "with no preamble, JSON, markdown or quotation marks.")
    template_lines='\n'.join(f'- {name}: {template}' for name,template in payload['templates'].items())
    variation_lines='\n'.join(f'- {key}: {value}' for key,value in payload['variation'].items())
    recent='\n'.join(f'- {item}' for item in payload.get('recent_final_prompts',[])) or '- none'
    user=(f'EPISODE TITLE: {payload["title"]}\n'
          f'SELECTED GENRE PROFILES: {", ".join(payload["selected_profiles"])}\n'
          f'GENRE TEMPLATES:\n{template_lines}\n'
          f'TRACK DETAILS: {json.dumps(payload["track"],ensure_ascii=False)}\n'
          f'TRACK-SPECIFIC VARIATION:\n{variation_lines}\n'
          f'RECENT FINAL PROMPTS TO AVOID REPEATING:\n{recent}\n'
          f'OUTPUT RULE: {payload["instructions"]}')
    if os.environ.get('DSSC_LLM_PROVIDER', os.environ.get('LLM_PROVIDER', 'bonsai')).strip().lower() in {'bonsai', 'local-bonsai'}:
        raw = _local_llm_text([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ], max_tokens=600, temperature=0.78, timeout=int(os.getenv('DSSC_LLM_TIMEOUT', '420')))
        return _clean_final_prompt(raw)
    body={"model":payload["model"],"messages":[
        {"role":"system","content":system},
        {"role":"user","content":user},
    ],"temperature":0.78,"max_tokens":600,"stream":False}
    url=os.getenv('DSSC_LM_URL','http://127.0.0.1:8081/v1/chat/completions')
    req=urllib.request.Request(url,data=json.dumps(body,ensure_ascii=False).encode('utf-8'),headers={'Content-Type':'application/json'},method='POST')
    try:
        with urllib.request.urlopen(req,timeout=int(os.getenv('DSSC_LLM_TIMEOUT','420'))) as response:
            result=json.loads(response.read().decode('utf-8'))
    except Exception as exc:
        raise RuntimeError(f"DSSC final music-prompt LLM call failed: {exc}") from exc
    try:
        return _clean_final_prompt(result['choices'][0]['message']['content'])
    except (KeyError,IndexError,TypeError) as exc:
        raise RuntimeError(f"DSSC final music-prompt LLM response had no text: {result}") from exc


def _variation_for_track(index,total,seed):
    cue=dict(VARIATION_CUES[(index-1)%len(VARIATION_CUES)])
    cue.update({"track_index":index,"track_count":total,"variation_seed":int(seed)})
    return cue


TRACK_NAME_LEDGER = Path(__file__).resolve().parent / 'track_name_ledger.json'

def _load_reserved_track_names():
    try:
        data=json.loads(TRACK_NAME_LEDGER.read_text(encoding='utf-8'))
        return {str(name).casefold() for name in data.get('track_names', []) if str(name).strip()}
    except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        raise RuntimeError(f'DSSC track-name ledger unavailable: {TRACK_NAME_LEDGER}: {exc}') from exc


def _record_track_name(name):
    data=json.loads(TRACK_NAME_LEDGER.read_text(encoding='utf-8'))
    names=list(data.get('track_names', []))
    if str(name).casefold() not in {str(existing).casefold() for existing in names}:
        names.append(str(name))
        data['track_names']=names
        tmp=TRACK_NAME_LEDGER.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding='utf-8')
        tmp.replace(TRACK_NAME_LEDGER)


def _generate_track_name(title,profile,track,variation,llm_call,model=None, reserved_names=None):
    request={"title":title,"profile":profile,"selected_profiles":[profile],"templates":templates_for_profiles([profile]),"track":track,"variation":variation,"reserved_track_names":sorted(reserved_names or set()),"model":model or os.getenv('DSSC_LLM_MODEL') or os.getenv('LLM_MODEL') or 'local-model',"instructions":"Create one memorable, original instrumental track name for this Deep Space Social Club release. It must be strongly influenced by the episode title, feel cinematic and electronic, suit the genre, and be 2-7 words. Return only the name, with no quotes, numbering, explanation, punctuation at the end, or words like Track/Theme/Remix. It MUST NOT match any reserved track name, including case-insensitive matches."}
    raw=str(llm_call(request)).strip().splitlines()[0].strip(' \\"\'')
    raw=re.sub(r'^(?:track|title|name)\\s*[:#-]\\s*','',raw,flags=re.I).strip(' \\"\'')
    raw=re.sub(r'[^A-Za-z0-9][^A-Za-z0-9 &\'’.-]*','',raw).strip(' .-')
    raw=re.sub(r'(?<=[a-z])(?=[A-Z])',' ',raw)
    words=raw.split()
    if not 2<=len(words)<=7: raise ValueError(f'LLM returned invalid track name: {raw!r}')
    return raw


def _final_prompt_request(title,profiles,track,variation,model,previous_prompts):
    return {"model":model,"title":title,"selected_profiles":list(profiles),"templates":templates_for_profiles(profiles),"track":track,"variation":variation,"recent_final_prompts":list(previous_prompts[-2:]),"instructions":"Write one final instrumental music-generation prompt. Use all selected templates. Make this track distinct from the recent prompts while remaining part of the same set. Keep the supplied duration and BPM range compatible. The beat must drop in within the first 30 seconds, the track must stay driving and pumping, and every beatless breakdown must be 7 seconds or shorter."}


def _generate_final_prompt(request,llm_call):
    text=_clean_final_prompt(llm_call(request))
    variation=request["variation"]
    bpm=', '.join(f'{name}: {value}' for name,value in request["track"]["bpm_ranges"].items())
    marker=f'TRACK VARIATION {variation["track_index"]}/{variation["track_count"]}'
    guard=(f'{marker}: episode/set identity "{request["title"]}"; {variation["energy_phase"]}; {variation["arrangement_focus"]}; '
           f'{variation["rhythmic_focus"]}; {variation["lead_focus"]}; {variation["texture_focus"]}; '
           'instrumental, no vocals; the beat must drop in within the first 30 seconds; '
           'keep the track driving and pumping; any beatless breakdown is no longer than 7 seconds; '
           'return the kick, bass and core groove immediately after every breakdown; '
           f'compatible BPM ranges: {bpm}.')
    if marker.lower() not in text.lower(): text=f'{text.rstrip(" .;,:")}. {guard}'
    return _clean_final_prompt(text)

def _track_count(target, requested=None):
    # An explicit track count is authoritative. Long-form DSSC tracks may
    # exceed the normal 3-6 minute planning range.
    if requested is not None and requested >= 1:
        return requested
    minimum=max(1,(target+359)//360)
    maximum=max(minimum,target//180)
    preferred=max(minimum,round(target/300))
    if requested is None: return min(maximum,preferred)
    if target < requested*180 or target > requested*360: return min(maximum,max(minimum,preferred))
    return max(minimum,min(maximum,requested))

def plan(title, minutes, tracks=None, *, llm_call=None, seed=None, llm_model=None, genre=None):
    profiles=[parse_profile(title, genre)[0]]
    seed=int(seed if seed is not None else time.time()*1000)%2147483647
    rng=random.Random(seed)
    target=rng.randint(60,120)*60 if minutes is None else max(180,minutes*60)
    tracks=_track_count(target,tracks)
    durations=[]; remaining=target
    for i in range(tracks):
        left=tracks-i-1
        # Keep every draw feasible for the tracks still to come. The old
        # lower-bound clamp on hi could force a 360s draw when fewer seconds
        # remained, producing a negative final remainder.
        lo=max(180, remaining-left*360)
        hi=min(360, remaining-left*180)
        if lo>hi: raise RuntimeError(f'cannot fit {target}s into {tracks} tracks of 180-360s')
        dur=remaining if left==0 else int(round(rng.triangular(lo,hi,300)))
        dur=max(lo,min(hi,dur)); durations.append(dur); remaining-=dur
    if remaining: raise RuntimeError(f'planner left {remaining}s unallocated')
    if llm_call is None:
        if os.environ.get('DSSC_LLM_PROVIDER', os.environ.get('LLM_PROVIDER', 'bonsai')).strip().lower() in {'bonsai', 'local-bonsai'}:
            llm_call=_local_llm_call
            selected_model=os.getenv('DSSC_LLM_MODEL') or os.getenv('LLM_MODEL') or 'bonsai-27b-q1_0'
        else:
            llm_call=_codex_llm_call
            selected_model='gpt-5.6-luna'
    else:
        selected_model=llm_model or os.getenv('DSSC_LLM_MODEL') or os.getenv('LLM_MODEL') or 'test-model'
    template_map=templates_for_profiles(profiles)
    out=[]; used_names=_load_reserved_track_names(); previous_prompts=[]; previous_bpm=None; previous_camelot=None
    for i,duration in enumerate(durations,1):
        primary=profiles[(i-1)%len(profiles)]
        bpm,camelot,key=_track_tempo_and_key(i,profiles,previous_bpm,previous_camelot,rng)
        track_context={"index":i,"count":tracks,"duration_seconds":duration,"bpm_ranges":{name:PROFILES[name]["bpm"] for name in profiles},"bpm":bpm,"key":key,"camelot":camelot}
        variation=_variation_for_track(i,tracks,rng.randrange(1,2147483647))
        request=_final_prompt_request(title,profiles,track_context,variation,selected_model,previous_prompts)
        final_prompt=PROFILES[primary]['music_template']
        final_prompt += f' Tempo: {bpm} BPM. Key: {key} ({camelot}). Change the arrangement and melodic voicing from the previous track while staying harmonically compatible on the Camelot Wheel. Slight variation: {variation["arrangement_focus"]}.'
        track_name=None
        for name_attempt in range(4):
            candidate=_generate_track_name(title,primary,track_context,variation,llm_call,selected_model,used_names)
            if candidate.casefold() not in used_names:
                track_name=candidate
                break
            previous_prompts.append(f'REJECTED DUPLICATE TRACK NAME: {candidate}. Return a genuinely different descriptive name.')
        if track_name is None:
            # Deterministic safety net: production must not fail because the
            # naming model repeats a valid title. Never use numeric suffixes.
            base = re.sub(r'[^A-Za-z0-9 ]+', ' ', title).strip() or 'Deep Space Ritual'
            fallback_suffixes = (
                'Neon Horizon', 'Chrome Afterglow', 'Midnight Circuit',
                'Violet Transmission', 'Electric Boulevard', 'Cassette Sunrise',
                'Digital Moonrise', 'Solaris Avenue', 'Static Reverie',
                'Frequency Cathedral', 'Dream Sequence', 'Night Signal',
            )
            for suffix in fallback_suffixes:
                candidate = f'{base} {suffix}'
                if candidate.casefold() not in used_names:
                    track_name = candidate
                    break
        if track_name is None:
            raise RuntimeError('No distinct track name available after LLM and deterministic fallback')
        used_names.add(track_name.casefold())
        _record_track_name(track_name)
        track={"index":i,"name":track_name,"track_name":track_name,"profile":primary,"template_profiles":list(profiles),"templates":dict(template_map),"prompt":final_prompt,"prompt_source":"llm","llm_model":selected_model,"prompt_request":request,"variation":variation,"duration":duration,"bpm":bpm,"key":key,"camelot":camelot,"duration":duration,"steps":8,"precision":"q8","device":"cuda","seed":rng.randrange(1,2147483647)}
        out.append(track); previous_prompts.append(final_prompt)
        previous_bpm=bpm; previous_camelot=camelot
    return out

def _wav_seconds(path):
    """Return WAV duration without relying on wave's limited codec support.

    ARIA can write IEEE-float WAV files (format tag 3), which Python's
    wave module rejects. Reading the RIFF fmt/data headers works for PCM,
    IEEE float, extensible WAV, and avoids requiring ffprobe on PATH.
    """
    path=Path(path)
    try:
        with path.open('rb') as f:
            if f.read(4)!=b'RIFF': raise RuntimeError(f'not a RIFF WAV: {path}')
            f.read(4)
            if f.read(4)!=b'WAVE': raise RuntimeError(f'not a WAVE file: {path}')
            sample_rate=None; block_align=None; data_bytes=None
            while True:
                header=f.read(8)
                if len(header)<8: break
                chunk_id,chunk_size=struct.unpack('<4sI',header)
                chunk=f.read(chunk_size)
                if chunk_size & 1: f.read(1)
                if chunk_id==b'fmt ' and len(chunk)>=16:
                    _tag,_channels,sample_rate,_byte_rate,block_align,_bits=struct.unpack('<HHIIHH',chunk[:16])
                elif chunk_id==b'data':
                    data_bytes=chunk_size
                if sample_rate and block_align and data_bytes is not None:
                    return data_bytes / float(block_align * sample_rate)
    except OSError as e:
        raise RuntimeError(f'cannot read WAV: {path}: {e}') from e
    except (struct.error,ValueError,ZeroDivisionError) as e:
        raise RuntimeError(f'invalid WAV header: {path}: {e}') from e
    raise RuntimeError(f'WAV has no usable fmt/data chunks: {path}')

def _sync_contract(ep,title,minutes,tracks,stage='planned',genre=None):
    c=ensure_episode(Path(ep)/'episode.json',title,minutes)
    template_profiles=[]
    for track in tracks:
        template_profiles.extend(track.get('template_profiles') or ([track['profile']] if track.get('profile') else []))
    template_profiles=list(dict.fromkeys(template_profiles))
    c.update({'title':title,'genre':genre or c.get('genre') or (template_profiles[0] if template_profiles else 'space-house'),'target_minutes':minutes,'tracks_manifest':str(Path(ep)/'tracks.json'),'genre_profiles':template_profiles,'music_templates':templates_for_profiles(template_profiles),'tracks':tracks,'planned_target_seconds':sum(t['duration'] for t in tracks),'stage':stage})
    save_episode(Path(ep)/'episode.json',c); return c

class AriaLock:
    @staticmethod
    def _owner_is_alive():
        try:
            raw=LOCK.read_text(encoding='ascii').strip()
            pid=int(raw)
            if pid<=0: return False
            os.kill(pid,0)
            return True
        except (FileNotFoundError,ValueError,ProcessLookupError,PermissionError,OSError):
            return False

    @classmethod
    def _remove_dead_lock(cls):
        if not LOCK.exists() or cls._owner_is_alive():
            return False
        try:
            LOCK.unlink()
            log('[ARIA] removed stale GPU lock from a dead process')
            return True
        except FileNotFoundError:
            return False

    def __enter__(self):
        deadline=time.time()+3600
        while True:
            try:
                fd=os.open(str(LOCK),os.O_CREAT|os.O_EXCL|os.O_WRONLY)
                os.write(fd,str(os.getpid()).encode()); os.close(fd); return self
            except FileExistsError:
                # A crashed generation can leave the sentinel behind forever.
                # Reclaim it only when the recorded owner is definitely dead.
                self._remove_dead_lock()
                if time.time()>deadline: raise TimeoutError('Timed out waiting for Aria GPU lock')
                if LOCK.exists():
                    log('[ARIA] waiting for GPU lock; LLM/other Aria work must finish first')
                    time.sleep(2)
    def __exit__(self,*exc):
        try:
            if self._owner_is_alive() and LOCK.read_text(encoding='ascii').strip()==str(os.getpid()):
                LOCK.unlink()
        except FileNotFoundError: pass

def _track_filename(track):
    name=re.sub(r'[^A-Za-z0-9 _.-]+','',str(track.get('track_name') or track.get('name') or f"Track {track['index']}"))
    name=re.sub(r'\s+',' ',name).strip(' .') or f"Track {track['index']}"
    return f"{int(track['index']):02d} - {name}.mp3"

def _kill_local_aria_server(server):
    """Kill only the ARIA server owning this local generation port."""
    parsed=urllib.parse.urlparse(server)
    if parsed.hostname not in (None,'127.0.0.1','localhost'): return
    port=parsed.port or 8321
    try:
        raw=subprocess.check_output(['netstat','-ano'],text=True,stderr=subprocess.DEVNULL)
        pids=set()
        for line in raw.splitlines():
            if f'127.0.0.1:{port}' in line and 'LISTENING' in line:
                pids.add(line.split()[-1])
        for pid in pids:
            if pid.isdigit(): subprocess.run(['taskkill','/F','/PID',pid],capture_output=True,check=False)
        if pids: log(f'[ARIA] killed stalled local server on port {port}; next track will restart it')
    except Exception as exc: log(f'[ARIA] could not kill stalled server: {exc}')


def generate_one(track, out, _retry=0):
    """Generate one instrumental track through Suno and download its MP3."""
    if not SUNO_API_KEY: raise RuntimeError('SUNO_API_KEY is not configured')
    prompt=str(track.get('prompt','')) + '\nINSTRUMENTAL ONLY. NO LYRICS. NO VOCALS. NO SPOKEN WORDS.'
    payload={'customMode':True,'instrumental':True,'model':SUNO_MODEL,'prompt':prompt,
             'style':str(track.get('style') or track.get('genre') or 'electronic'),
             'title':str(track.get('track_name') or track.get('name') or f"Track {track['index']}"),
                          'duration':max(180,min(480,int(track.get('duration',180)))),'negativeTags':'vocals, lyrics, singing, spoken word',
             'callBackUrl':os.getenv('SUNO_CALLBACK_URL','https://example.com/dssc-suno-callback')}
    if SUNO_MODEL == 'V4_5ALL':
        payload.pop('duration', None)
    headers={'Authorization':f'Bearer {SUNO_API_KEY}','Content-Type':'application/json','User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) DSSC/1.0'}
    def call(url, method='GET', body=None, timeout=60):
        req=urllib.request.Request(url,data=(json.dumps(body).encode() if body is not None else None),headers=headers,method=method)
        with urllib.request.urlopen(req,timeout=timeout) as r:return json.loads(r.read())
    try:
        result=call(SUNO_BASE+'/generate','POST',payload)
        data=result.get('data') or result; task=data.get('taskId') or data.get('task_id')
        if not task: raise RuntimeError(f'Suno did not return taskId: {str(result)[:500]}')
        track['suno_task_id']=task; track['provider']='suno'; track['instrumental']=True; track['model']=SUNO_MODEL
        log(f'[SUNO] track {track["index"]} task {task} submitted (instrumental)')
        deadline=time.time()+1800
        while time.time()<deadline:
            info=call(SUNO_BASE+'/generate/record-info?taskId='+urllib.parse.quote(str(task)))
            d=info.get('data') or info; status=str(d.get('status','')).upper()
            if status in ('SUCCESS','COMPLETED'):
                items=((d.get('response') or {}).get('sunoData') or (d.get('response') or {}).get('data') or [])
                if not items: raise RuntimeError('Suno completed without audio data')
                audio=items[0].get('audioUrl') or items[0].get('audio_url')
                if not audio: raise RuntimeError('Suno completed without audioUrl')
                with urllib.request.urlopen(urllib.request.Request(audio,headers={'User-Agent':'DSSC/1.0'}),timeout=180) as r: tmp=out.with_suffix('.tmp'); tmp.write_bytes(r.read())
                os.replace(tmp,out); track['suno_audio_url']=audio; track['actual_duration']=items[0].get('duration'); return
            if status in ('FAILED','ERROR'): raise RuntimeError(f'Suno task failed: {str(d)[:1000]}')
            log(f'[SUNO] track {track["index"]} status={status or "GENERATING"}')
            time.sleep(10)
        raise TimeoutError('Suno task timed out after 30 minutes')
    except Exception:
        try: out.with_suffix('.tmp').unlink(missing_ok=True)
        except OSError: pass
        raise


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--title',required=True); ap.add_argument('--genre',default=''); ap.add_argument('--minutes',type=int); ap.add_argument('--tracks',type=int,default=None); ap.add_argument('--root',default=str(ROOT/'episodes')); ap.add_argument('--regenerate',type=int); ap.add_argument('--regenerate-list',default=''); args=ap.parse_args()
    ep=Path(args.root)/slug(args.title); ep.mkdir(parents=True,exist_ok=True); ensure_episode(ep/'episode.json',args.title); manifest=ep/'tracks.json'; state=load(manifest)
    if args.regenerate_list:
        wanted={int(x.strip()) for x in args.regenerate_list.split(',') if x.strip().isdigit()}; tracks=state.get('tracks',[]); selected=[t for t in tracks if t['index'] in wanted]
        if not selected: raise SystemExit('no matching tracks selected')
        
        tracks_dir=ep/'tracks'; tracks_dir.mkdir(parents=True,exist_ok=True)
        with AriaLock():
            for n,t in enumerate(selected,1): generate_one(t,tracks_dir/_track_filename(t)); t['regenerated_at']=time.time(); log(f'[REVIEW] {n}/{len(selected)} overwritten track {t["index"]}')
        state['stage']='review'; save(manifest,state); _sync_contract(ep,args.title,state.get('minutes'),tracks,'review'); return
    if args.regenerate:
        tracks=state.get('tracks',[]); t=next((x for x in tracks if x['index']==args.regenerate),None)
        if not t: raise SystemExit(f'track not found: {args.regenerate}')
        
        tracks_dir=ep/'tracks'; tracks_dir.mkdir(parents=True,exist_ok=True)
        with AriaLock(): generate_one(t,tracks_dir/_track_filename(t))
        t['regenerated_at']=time.time(); save(manifest,state); _sync_contract(ep,args.title,state.get('minutes'),tracks,'review'); log(f'[REVIEW] track {args.regenerate} overwritten'); return
    log('[TASK START] planning')
    if not state.get('tracks'):
        tracks=plan(args.title,args.minutes,args.tracks,genre=args.genre)
    else:
        tracks=state.get('tracks',[])
        log(f'[RESUME] reusing {len(tracks)} saved track prompts from {manifest}')
    state={'version':1,'title':args.title,'genre':args.genre,'minutes':args.minutes,'planned_target_seconds':sum(t['duration'] for t in tracks),'tracks':tracks,'stage':'planned'}; save(manifest,state); _sync_contract(ep,args.title,args.minutes,tracks,'planned',args.genre)
    log(f'[LLM] {len(tracks)} track prompts/settings persisted to {manifest}')
    log('[TASK DONE] planning')
    log('[TASK START] aria-generation')
    
    tracks_dir=ep/'tracks'; tracks_dir.mkdir(parents=True,exist_ok=True)
    pending=[]
    for n,t in enumerate(tracks,1):
        track_path=tracks_dir/_track_filename(t)
        if track_path.is_file() and track_path.stat().st_size >= 1000:
            t['actual_duration']=float(t.get('actual_duration') or 0); t['file_name']=track_path.name
            log(f'[SUNO] {n}/{len(tracks)} existing track reused ({t["actual_duration"]:.1f}s)')
        else:
            pending.append((n,t,track_path))
    if pending:
        log(f'[SUNO] submitting {len(pending)} tracks concurrently')
        with ThreadPoolExecutor(max_workers=min(20,len(pending))) as pool:
            futures={pool.submit(generate_one,t,path):(n,t,path) for n,t,path in pending}
            for future in as_completed(futures):
                n,t,track_path=futures[future]
                future.result()
                t['actual_duration']=float(t.get('actual_duration') or t.get('duration') or 0)
                t['file_name']=track_path.name
                save(manifest,state)
                log(f'[SUNO] {n}/{len(tracks)} complete ({t["actual_duration"]:.1f}s)')
    state['actual_target_seconds']=round(sum(t['actual_duration'] for t in tracks),3); state['stage']='review'; save(manifest,state); _sync_contract(ep,args.title,args.minutes,tracks,'review'); c=load_episode(ep/'episode.json'); c['actual_target_seconds']=state['actual_target_seconds']; save_episode(ep/'episode.json',c); log('[TASK DONE] aria-generation'); log('[REVIEW] tracks ready for browser listening and checkbox regeneration')
if __name__=='__main__': main()

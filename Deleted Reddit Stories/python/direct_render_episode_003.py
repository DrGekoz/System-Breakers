import json, subprocess
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent))
from audio_normalization import normalize_peak_0db

B = Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories')
E = B / 'episodes' / 'episode_003'
M = json.loads((E / 'tts_manifest.json').read_text(encoding='utf-8'))

BGS = {
    1: 'woman getting scared freaked out hands pushing the wall and the wall stretching or something.mp4',
    2: 'giant shadow man emerges from the fog.mp4',
    3: 'dolly sideways flickering lights staircase stairs asylum school or something.mp4',
    4: 'tangled wires hacking hacker.mp4',
    5: 'shadow man silhouette black smoke.mp4',
}

def probe_duration(path):
    r = subprocess.run([FFPROBE, '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(path)], capture_output=True, text=True, check=True)
    return float(r.stdout.strip())

def q(path):
    return str(path).replace('\\', '/').replace("'", "\\'").replace(':', '\\:')

def movie(path, duration):
    return f"movie='{q(path)}':loop=1,setpts=PTS-STARTPTS,fps=30,scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440,setsar=1,trim=duration={duration:.3f},setpts=PTS-STARTPTS"

def normalized_section_audio(source, label):
    out=E/'final_audio_0db'/f'{label}_audio_0db.wav'; out.parent.mkdir(parents=True,exist_ok=True)
    normalize_peak_0db(source,out); return out

def audio(path, duration):
    return f"amovie='{q(path)}',aresample=48000,atrim=duration={duration:.3f},asetpts=PTS-STARTPTS"

blocks = []
pairs = []
i = 0

def seg(video_expr, audio_expr):
    global i
    blocks.append(f"{video_expr}[v{i}];{audio_expr}[a{i}]")
    pairs.append((f'v{i}', f'a{i}'))
    i += 1

# Warning must precede the intro. The warning audio carries the click track/boom mix.
warning = E / 'title_renders' / 'warning_final.mp4'
warning_audio = normalized_section_audio(E / 'warning_authoritative.wav', 'warning')
seg(movie(warning, probe_duration(warning)), audio(warning_audio, probe_duration(warning_audio)))

# Use the verified processed Synctoon assets, not the stale manifest names.
intro_candidates = [
    E / 'synctoon' / 'episode_003_intro_final_remotion_effects.mp4',
]
intro = next((p for p in intro_candidates if p.exists()), None)
if intro is None:
    raise FileNotFoundError('No verified Deleted Reddit Stories Episode 3 intro asset found')
intro_audio = normalized_section_audio(E / 'intro_authoritative.wav', 'intro')
seg(movie(intro, probe_duration(intro)), audio(intro_audio, probe_duration(intro_audio)))

# Story titles are rendered videos with their own TTS/click/boom audio.
for story in range(1, 6):
    title = E / 'titles' / f'clip_{story:02d}.mp4'
    if not title.exists():
        title = E / 'title_renders' / f'title_{story:02d}_final.mp4'
    d = probe_duration(title)
    seg(movie(title, d), audio(title, d))

    for part in [x for x in M['parts'] if int(x['story']) == story]:
        d = float(part['duration'])
        bg = B / 'assets' / 'backgrounds' / BGS[story]
        card = E / 'cards' / Path(part['card_path']).name
        tts = Path(part['tts_path'])
        if not bg.exists() or not card.exists() or not tts.exists():
            raise FileNotFoundError(f'Missing story asset: bg={bg.exists()} card={card.exists()} tts={tts.exists()}')
        v = f"{movie(bg, d)}[bg{i}];movie='{q(card)}':loop=1,format=rgba,trim=duration={d:.3f},setpts=PTS-STARTPTS[card{i}];[bg{i}][card{i}]overlay=0:0:format=auto,format=yuv420p"
        seg(v, audio(tts, d))

    if story < 5:
        candidates = [
            E / 'synctoon' / f'episode_003_transition_{story:02d}_isolated' / f'episode_003_transition_{story:02d}_isolated_final_remotion_effects.mp4',
            E / 'synctoon' / f'episode_003_transition_{story:02d}_fresh' / f'episode_003_transition_{story:02d}_fresh_final_remotion_effects.mp4',
        ]
        transition = next((p for p in candidates if p.exists()), None)
        if transition is None: raise FileNotFoundError(f'No isolated transition {story:02d}: {candidates}')
        d = probe_duration(transition)
        transition_audio = normalized_section_audio(E / 'transitions' / f'transition_{story:02d}_authoritative.wav', f'transition_{story:02d}')
        seg(movie(transition, d), audio(transition_audio, probe_duration(transition_audio)))

# Outro includes the required Geko video/effects, CTA, and fade-to-black.
outro_candidates = [
    E / 'synctoon' / 'episode_003_outro_fresh_proven' / 'episode_003_outro_fresh_proven_final_remotion_effects.mp4',
]
outro = next((p for p in outro_candidates if p.exists()), None)
if outro is None:
    raise FileNotFoundError('No verified Deleted Reddit Stories Episode 3 outro asset found')
outro_audio = normalized_section_audio(E / 'outro_authoritative.wav', 'outro')
seg(movie(outro, probe_duration(outro)), audio(outro_audio, probe_duration(outro_audio)))

# Chunked assembly avoids opening 1,831 movie/amovie sources in one filter graph.
# Each chunk is rendered independently, concatenated, then music is mixed once.
import shutil

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
CHUNK_SIZE = 50
chunk_dir = E / 'render_chunks'
if chunk_dir.exists(): shutil.rmtree(chunk_dir)
chunk_dir.mkdir(parents=True)
chunk_files=[]
for start in range(0, len(pairs), CHUNK_SIZE):
    subset=pairs[start:start+CHUNK_SIZE]
    chunk_blocks=blocks[start:start+CHUNK_SIZE]
    labels=''.join(f'[{v}]' for v,a in subset)
    audios=''.join(f'[{a}]' for v,a in subset)
    graph=';'.join(chunk_blocks+[f'{labels}concat=n={len(subset)}:v=1:a=0[vout];{audios}concat=n={len(subset)}:v=0:a=1[aout]'])
    graph_path=chunk_dir/f'chunk_{start//CHUNK_SIZE:04d}.txt'; graph_path.write_text(graph,encoding='utf-8')
    out=chunk_dir/f'chunk_{start//CHUNK_SIZE:04d}.mp4'
    subprocess.run([FFMPEG,'-y','-v','error','-filter_complex_threads','1','-filter_threads','1','-threads','1','-filter_complex_script',str(graph_path),'-map','[vout]','-map','[aout]','-c:v','hevc_nvenc','-preset','p7','-rc','vbr','-cq','28','-b:v','0','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(out)],check=True,timeout=3600)
    chunk_files.append(out)
concat_list=chunk_dir/'chunks.txt'; concat_list.write_text(''.join(f"file '{p.as_posix()}'\n" for p in chunk_files),encoding='utf-8')
no_music=chunk_dir/'episode_no_music.mp4'
subprocess.run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(concat_list),'-c','copy',str(no_music)],check=True,timeout=3600)
music = B / 'cache' / 'music' / 'episode_004_music_bed_2h.mp3'
if not music.exists(): raise FileNotFoundError(music)
total = sum(probe_duration(p) for p in [warning, intro, outro]) + sum(float(x['duration']) for x in M['parts'])
out=E/'episode_003_final.mp4'
subprocess.run([FFMPEG,'-y','-v','error','-i',str(no_music),'-stream_loop','-1','-i',str(music),'-filter_complex',f'[1:a]aresample=48000,volume=-18dB,atrim=duration={total:.3f}[music];[0:a][music]amix=inputs=2:duration=first:dropout_transition=5[aout]','-map','0:v','-map','[aout]','-c:v','copy','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(out)],check=True,timeout=3600)
print('FINAL_RENDER_SEGMENTS',len(pairs)); print('FINAL_DURATION_TARGET',total); print('FINAL',out)

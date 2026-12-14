"""Motion Director as the base picture; sourced media can only occupy an inset."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import json
import re
import subprocess

from . import config
from .audio_class import MixPlan
from .motion import MotionDirector
from .timeline import Shot, Timeline, VisualCandidate
from .voice import Clip


enhance_prompt = "clean this up and enhance so it's ready for a production video"


def needs_enhancement(width: int, height: int) -> bool:
    return max(width, height) < 1280 or min(width, height) < 720


def _words(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", value.lower())


def mention_tokens(value: str) -> tuple[str, ...]:
    """Match subwords exactly; support spell-outs produced for TTS (e.g. audio dot C P P)."""
    words = re.findall(r'[a-z0-9]+', value.casefold())
    normalized = []
    i = 0
    while i < len(words):
        if words[i:i+2] == ['c','plusplus'] or words[i:i+3] == ['c','plus','plus']:
            normalized.append('cpp')
            i += 3 if words[i:i+3] == ['c','plus','plus'] else 2
        elif words[i:i+3] == ['c','p','p']:
            normalized.append('cpp')
            i += 3
        elif words[i] in {'dot','dash','underscore'} and i and i+1 < len(words):
            i += 1
        else:
            normalized.append(words[i])
            i += 1
    return tuple(normalized)


def contains_mention(text: str, subject: str) -> bool:
    words, name = mention_tokens(text), mention_tokens(subject)
    return bool(name) and any(words[i:i+len(name)] == name for i in range(len(words)-len(name)+1))


def _match(text: str, candidate: VisualCandidate) -> bool:
    name = candidate.subject or candidate.alt
    if candidate.role == 'person':
        # Don't let tool pronounceability heuristics change a person's identity.
        parts = _words(name)
        return len(parts) >= 2 and f" {' '.join(parts)} " in f" {' '.join(_words(text))} "
    return contains_mention(text,name)


def plan_shots(clips: list[Clip], candidates: list[VisualCandidate]) -> list[dict]:
    if not clips:
        raise ValueError('no narration to time')
    # An episode can show media on one in six narration beats, no consecutive
    # insets, and once per subject. Unmatched media is never distributed as filler.
    budget = max(1, len(clips) // 6)
    plan = []
    used = set()
    last = -6
    for i, clip in enumerate(clips):
        text = clip.display_text
        inset = None
        if budget and i - last >= 3:
            eligible = [c for c in candidates if c.role in {'person', 'readme', 'illustration'}
                        and c.path not in used and tuple(_words(c.subject or c.alt)) not in used
                        and _match(text, c) and (not c.is_video or c.duration_sec > 0)]
            if eligible:
                inset = eligible[0]
                used.update((inset.path, tuple(_words(inset.subject or inset.alt))))
                budget -= 1
                last = i
        if inset and inset.is_video and (not inset.audio or inset.has_speech):
            plan.append(dict(duration=inset.duration_sec, move_text=text, inset=inset,
                             narration=None, speech=True, index=i, part=0))
            inset = None
        ms = round(clip.duration_sec * 1000)
        count = max(1, (ms + 5999) // 6000)
        for part in range(count):
            end = (part + 1) * ms // count
            start = part * ms // count
            plan.append(dict(duration=(end-start)/1000, move_text=text,
                             inset=inset if part == 0 else None,
                             narration=clip if part == 0 else None,
                             speech=False, index=i, part=part))
    return plan


def _copy(text: str, limit: int = 96) -> str:
    # Windows cmd shim needs shell-safe text; the live render receives no markup.
    value = ' '.join(re.sub(r"[^\w\s.,!?'\-]", ' ', text, flags=re.ASCII).split())
    if len(value) > limit:
        value = value[:limit+1].rsplit(' ', 1)[0].rstrip('.,')
    return value or 'What happened next'


def move_for(show: str, text: str, index: int, part: int) -> tuple[str, dict]:
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    sentence = sentences[min(part, len(sentences)-1)]
    line = _copy(sentence, 68)
    short = _copy(sentence, 32)
    if (index + part) % 3 == 1:
        return 'typewriter', {'line': short, 'pre': {'radio':'NEWS DESK','sauce':'TOOL NOTES','iceberg':'FIELD NOTES'}[show], 'centre': 'yes'}
    if show == 'iceberg' and (index+part) % 3 == 0:
        return 'iceberg-reveal', {'topLabel': 'ICEBURG FILES', 'topValue': 'THE SURFACE',
                                  'bottomLabel': 'BELOW THE SURFACE', 'bottomValue': short}
    kicker = {'radio': 'GEKZ RADIO', 'sauce': 'THE SAUCE', 'iceberg': 'ICEBURG VIDEOS'}[show]
    # The newspaper template contains hard-coded filler copy in its artwork.
    # This template accepts every visible text field instead.
    return 'index-card-flip', {'question': line, 'answer': kicker, 'side': 'left'}


def _run(cmd: list[str]) -> None:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    if p.returncode:
        raise RuntimeError(f'{cmd[0]} failed: {p.stderr[-1300:]}')


def _frame_picture(move: Path, out: Path, duration: float, source_duration: float,
                   inset: VisualCandidate | None, media_note: str | None = None) -> None:
    # The graphic covers the entire shot, never loops through its entrance, and
    # the parent Composer owns exact cumulative frame counts/audio placement.
    fps = config.VIDEO_FPS
    graph = f'[0:v]setpts={duration/source_duration:.8f}*PTS,fps={fps},scale=1920:1080,setsar=1'
    badge = None
    if inset:
        graph += ',split=2[ground][main];[ground]boxblur=20:2,eq=brightness=-0.30[g];'
        graph += '[main]scale=1216:684[m];[g][m]overlay=48:198:shortest=1[panel];'
        graph += ('[1:v]setpts=PTS-STARTPTS,scale=570:460:force_original_aspect_ratio=decrease,'
                  'setsar=1,pad=570:460:(ow-iw)/2:(oh-ih)/2:color=0x0b1220[inset];'
                  '[panel]drawbox=x=1284:y=297:w=586:h=476:color=0x7ca6d9:t=fill[b];'
                  '[b][inset]overlay=1292:305:eof_action=repeat')
        if media_note in {'AI ILLUSTRATION','AI ENHANCED IMAGE'}:
            from PIL import Image, ImageDraw, ImageFont
            badge = out.with_suffix('.badge.png')
            art = Image.new('RGBA',(330,44),(9,20,37,238))
            font = ImageFont.truetype('C:/Windows/Fonts/arialbd.ttf',23)
            ImageDraw.Draw(art).text((12,9),media_note,font=font,fill=(255,255,255,255))
            art.save(badge)
            graph += '[image];[image][2:v]overlay=1292:790:eof_action=repeat'
    graph += f',tpad=stop_mode=clone:stop_duration=1,format=yuv420p[v]'
    cmd = ['ffmpeg','-hide_banner','-v','error','-nostdin','-y','-filter_complex_threads','1','-i',str(move)]
    if inset:
        if not inset.is_video:
            cmd += ['-loop','1','-framerate',str(fps)]
        cmd += ['-i',str(inset.path)]
    if badge:
        cmd += ['-i',str(badge)]
    tmp = out.with_name(out.stem+'.partial.mp4')
    _run(cmd + ['-filter_complex',graph,'-map','[v]','-an','-frames:v',str(max(1,round(duration*fps))),
                '-c:v','libx264','-threads','4','-preset','ultrafast','-crf','16',str(tmp)])
    tmp.replace(out)


def build_motion_timeline(show: str, clips: list[Clip], candidates: list[VisualCandidate],
                          directory: Path, md: MotionDirector | None = None) -> Timeline:
    md = md or MotionDirector()
    directory.mkdir(parents=True, exist_ok=True)
    shots = []
    ledger = []
    cursor = 0.0
    plan = plan_shots(clips,candidates)
    for i,row in enumerate(plan):
        duration, inset = row['duration'], row['inset']
        media_note = None
        original_inset = inset
        if inset:
            from dataclasses import replace
            from .inset_media import codex_art, polish
            try:
                if inset.role == 'illustration':
                    asset = codex_art('Generate a text-free editorial illustration, not a real photograph. '+inset.alt,
                                      directory/'editorial_art')
                    inset = replace(inset,path=asset)
                    media_note = 'AI ILLUSTRATION'
                else:
                    inset = polish(inset,directory/'editorial_art')
                    if inset.path != original_inset.path:
                        media_note = 'AI ENHANCED IMAGE'
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                # A missing optional inset must not turn a graphic into full-screen fallback footage.
                print(f'  Inset omitted ({inset.subject}): {exc}', flush=True)
                media_note = f'OMITTED: {exc}'
                inset = None
        mid, params = move_for(show,row['move_text'],row['index'],row['part'])
        key = sha256(json.dumps([show,mid,params],sort_keys=True).encode()).hexdigest()[:16]
        move = directory/f'md_{key}.mp4'
        audit = md.audit(move)
        if not audit['ok']:
            md.render_move(mid,move,show=show,vars=params)
            audit = md.audit(move)
        if not audit['ok']:
            raise RuntimeError(f'invalid Motion Director background: {move}')
        asset_sig = sha256(inset.path.read_bytes()).hexdigest() if inset else ''
        scene_key = sha256(f'v2:{key}:{duration}:{asset_sig}:{media_note}'.encode()).hexdigest()[:16]
        canvas = directory/f'canvas_{scene_key}.mp4'
        if not md.audit(canvas)['ok']:
            _frame_picture(move,canvas,duration,audit['duration_sec'],inset,media_note)
        speech = row['speech']
        asset_audio = inset.path if inset and (speech or inset.has_music) else None
        shots.append(Shot(index=i,kind='speech' if speech else 'narration',duration_sec=duration,
                          visual=canvas,motion='none',narration=row['narration'],asset_audio=asset_audio,
                          mix=MixPlan(music='clip' if asset_audio else 'ours', narration='held' if speech else 'over'),
                          label=mid,_start=round(cursor,3)))
        ledger.append({'start':round(cursor,3),'duration':duration,'move':mid,'vars':params,
                       'base':str(move),'canvas':str(canvas),'inset':str(inset.path) if inset else None,
                       'inset_type':inset.role if inset else None, 'inset_note': media_note,
                       'source_url': original_inset.source_url if original_inset else '',
                       'source_page': original_inset.page_url if original_inset else ''})
        cursor += duration
        print(f'  Motion canvas {i+1}/{len(plan)}: {mid}' + (' + inset' if inset else ''),flush=True)
    (directory/'placement.json').write_text(json.dumps(ledger,indent=2),encoding='utf-8')
    return Timeline(shots)

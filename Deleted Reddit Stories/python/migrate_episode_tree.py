"""Migrate an episode to the canonical resumable tree.
Run only after the production process is stopped/completed.
"""
from pathlib import Path
import argparse, shutil, json

def move(src, dst):
    if not src.exists(): return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists(): return
    shutil.move(str(src), str(dst))

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('episode'); a=ap.parse_args(); ep=Path(a.episode)
    # Immutable source/cache data
    move(ep/'reddit_raw', ep/'source'/'reddit_raw')
    # One directory per story for all authoritative source/audio/card outputs.
    for n in (1,2,3):
        s=f'story_{n:02d}'; d=ep/'stories'/s
        for name in (f'{s}.json',f'{s}_transcript.txt',f'{s}_authoritative.wav',f'{s}_comments_transcript.txt',f'{s}_comments_authoritative.wav'):
            move(ep/name,d/'source' if name.endswith(('.json','.txt')) and 'comments' not in name else 'audio')
        move(ep/'cards'/s,d/'visuals'/'cards')
        move(ep/'synctoon'/f'{s}_comments',d/'visuals'/'comments'/'synctoon')
        move(ep/'tts_sentences'/s,d/'audio'/'sentences')
    move(ep/'tts_normalized',ep/'audio'/'normalized')
    move(ep/'cards',ep/'_legacy'/'cards_remaining')
    move(ep/'synctoon',ep/'_legacy'/'synctoon_remaining')
    move(ep/'temp',ep/'work'/'temp')
    manifest={'schema_version':2,'layout':'stories/story_XX/{source,audio,visuals}; source/reddit_raw; work; final','migrated':True}
    (ep/'episode_tree.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
if __name__=='__main__': main()

import json, os, sys
from pathlib import Path
os.environ.update({
    'WEB_RESUME':'1','WEB_EPISODE':'20','SKIP_RESUME_MENU':'1',
    'RESUME_REGEN_OPTIONS':json.dumps({'video_render':True}),
    'MUSIC_BACKEND':'pixabay',    'YOUTUBE_UPLOAD_ENABLED':'0','UPLOAD_TO_YOUTUBE':'0','WEB_UPLOAD_TO_YOUTUBE':'0',
    'RESOLUTION':'1440p','IMAGE_BACKEND':'codex','STYLE':'arcane',
    'REGEN_IMAGES':'0','REGEN_CHAPTERS':'0','REGEN_VIDEO':'1',
    'REMOTION_NO_FALLBACK':'1',})
project=Path(__file__).resolve().parent
# Force a fresh mix while reusing the persistent Pixabay bed, images, TTS, and parallax.
# Never delete the Pixabay source bed: it is a reusable downloaded asset.
stale = project/'episodes/ep020/audio/mix.wav'
if stale.exists(): stale.unlink()
sys.path.insert(0,str(project))

import crayon_lore
state=json.loads((project/'.resume_state.ep020.json').read_text(encoding='utf-8'))
crayon_lore._resume_episode(state)
print('[DONE] ep020 keyword-title rerender finished')

import json
from pathlib import Path
files=json.loads(Path('temp/gopeed/resolve_result.json').read_text(encoding='utf-8'))['data']['res']['files']
selected=set(json.loads(Path('temp/gopeed/retry_five.json').read_text(encoding='utf-8'))['opts']['selectFiles'])
root=Path('cache/sfx_library/torrent-grab-retry/Ghosthack x Boom Library - Sound FX & Foley Bundle')
completed=[]; incomplete=[]
for i in selected:
    f=files[i]; p=root/f['path']/f['name']
    if p.exists(): completed.append(i)
    elif p.with_suffix(p.suffix+'.part').exists(): incomplete.append(i)
allwav=list(root.rglob('*.wav'))
selected_paths={str((root/files[i]['path']/files[i]['name']).resolve()).casefold() for i in selected}
extras=[p for p in allwav if str(p.resolve()).casefold() not in selected_paths]
print('task indices',len(selected),'complete selected',len(completed),'partial selected',len(incomplete))
print('all completed wav files',len(allwav),'nonselected examples',[(str(p.relative_to(root)),p.stat().st_size) for p in extras[:10]])

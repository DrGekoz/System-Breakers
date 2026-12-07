import json
from pathlib import Path
root=Path('cache/sfx_library/torrent-grab/Ghosthack x Boom Library - Sound FX & Foley Bundle')
sel=json.loads(Path('temp/gopeed/selection.json').read_text(encoding='utf-8'))
task=json.loads(Path('temp/gopeed/task_final.json').read_text(encoding='utf-8'))['data']
create=json.loads(Path('temp/gopeed/create_task.json').read_text(encoding='utf-8'))
idx=set(create['opts']['selectFiles'])
opts=task['meta']['opts']['selectFiles']
print('task status',task['status'],'task opts count',len(opts),'selection count',len(idx))
print('stored options equal submitted:',set(opts)==idx)
print('progress:',task['progress'])
files=json.loads(Path('temp/gopeed/resolve_result.json').read_text(encoding='utf-8'))['data']['res']['files']
seen=set()
for concept,picks in sel['per_concept'].items():
    for pick in picks:
        i=pick['index']
        if i in seen: continue
        seen.add(i)
        f=files[i]
        path=root/f['path']/f['name']
        if not path.exists(): print('missing',i,'selected?',i in idx,'stored?',i in opts,repr(f['name']), 'partial?',path.with_suffix(path.suffix+'.part').exists())

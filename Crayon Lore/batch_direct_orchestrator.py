import json, re, shutil, sys
from pathlib import Path

SOURCE = Path(r'F:/aaaaaVIBECODING/z-Obby-Memory/Crayon Lore')
ROOT = Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore')

# This is intentionally independent of the prohibited legacy crayon_lore.py.
def paragraphs(text):
    return [x.strip() for x in re.split(r'\n\s*\n', text) if x.strip()]

def main():
    if (ROOT / 'crayon_lore.py').exists():
        print('[CHECK] legacy entry point present but will not be executed')
    for ep in range(3, 13):
        srcs = sorted(SOURCE.glob(f'{ep:02d}*.md'))
        if not srcs:
            raise FileNotFoundError(f'episode {ep:03d} source missing')
        src = srcs[0]
        out = ROOT / 'episodes' / f'ep{ep:03d}'
        py = out / 'python'
        py.mkdir(parents=True, exist_ok=True)
        (out / 'source.md').write_bytes(src.read_bytes())
        text = src.read_text(encoding='utf-8', errors='replace')
        title = next((x.lstrip('#').strip() for x in text.splitlines() if x.startswith('#')), src.stem)
        paras = paragraphs('\n'.join(x for x in text.splitlines() if not x.startswith('#')))
        intake = {'episode': ep, 'source': str(src), 'title': title, 'paragraph_count': len(paras), 'legacy_executed': False, 'status': 'intake_complete'}
        (out / 'python' / 'intake_manifest.json').write_text(json.dumps(intake, indent=2), encoding='utf-8')
        print(f'[OK] EP{ep:03d} intake: {len(paras)} source paragraphs -> {out}')

if __name__ == '__main__':
    main()

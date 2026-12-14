import json, re
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')

def clean(s):
    s=re.sub(r'```.*?```','',s,flags=re.S)
    return re.sub(r'\s+',' ',s).strip()

def main():
    for n in range(3,18):
        ep=ROOT/f'ep{n:03d}'; src=ep/'source.md'; text=src.read_text(encoding='utf-8',errors='replace')
        lines=text.splitlines(); title=next((re.sub(r'^#+\s*','',x).strip() for x in lines if x.startswith('#')),src.stem)
        chapters=[]
        for m in re.finditer(r'```chapter\s*(.*?)```', text, re.S|re.I):
            meta=dict(re.findall(r'^([a-z_]+):\s*(.*)$',m.group(1),re.M|re.I))
            if meta.get('chapter_number') and meta.get('chapter_title'):
                chapters.append({'number':int(meta['chapter_number']),'title':meta['chapter_title'].strip(),'source':'markdown_codebox'})
        body=re.sub(r'```(?:shot_\d+|image_refs_\d+|location_\d+|family_\d+|chapter).*?```','',text,flags=re.S|re.I)
        body='\n'.join(x for x in body.splitlines() if not x.startswith('#'))
        blocks=[clean(x) for x in re.split(r'\n\s*\n',body) if clean(x)]
        units=[]
        for pi,b in enumerate(blocks):
            sentences=[clean(x) for x in re.split(r'(?<=[.!?])\s+',b) if clean(x)]
            for si,s in enumerate(sentences):
                ch=re.search(r'\bChapter\s+(\d+)\s*[-:–—]\s*(.+)',s,re.I)
                voices=[x for x in re.findall(r'\[([^\]]+)\]',s) if not x.startswith('/') and x.lower() not in ('narrator',) and not x.lower().startswith('crayon lore')]
                units.append({'index':len(units),'source_paragraph':pi,'sentence_index':si,'text':s,'voice_tags':voices,'chapter':({'number':int(ch.group(1)),'title':ch.group(2).strip()} if ch else None),'status':'manifested'})
        manifest={'episode':n,'title':title,'source':str(src),'source_paragraphs':len(blocks),'units':units,'chapters':chapters,'legacy_executed':False,'pipeline':'direct_nonlegacy','status':'manifest_complete'}
        (ep/'python'/'narration_plan.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding='utf-8')
        print(f'[OK] EP{n:03d}: {len(blocks)} paragraphs, {len(units)} narration units, {len(manifest["chapters"])} chapter markers')
if __name__=='__main__': main()

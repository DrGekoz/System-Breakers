import re,json
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')

def title_for(text,n):
    s=re.sub(r'[*_`#]','',text).strip()
    s=re.sub(r'\s+',' ',s)
    s=re.sub(r'^(the|a|an)\s+','',s,flags=re.I)
    s=re.split(r'[.!?]',s)[0].strip()
    words=s.split()[:7]
    return ' '.join(words).rstrip(',:;') or f'The Story Continues {n}'

def main():
  for n in range(3,13):
    p=ROOT/f'ep{n:03d}'/'source.md'; raw=p.read_text(encoding='utf-8',errors='replace')
    if re.search(r'```chapter\s',raw,re.I): print(f'[KEEP] EP{n:03d} chapters already present'); continue
    lines=raw.splitlines(); title=next((x.lstrip('#').strip() for x in lines if x.startswith('#')),p.stem)
    body='\n'.join(x for x in lines if not x.startswith('#'))
    blocks=[x.strip() for x in re.split(r'\n\s*\n',body) if x.strip()]
    count=5 if len(blocks)>=25 else 3
    points=[]
    for i in range(count): points.append(min(len(blocks)-1, round(i*len(blocks)/count)))
    out=[f'# {title}','', '## Intro','']
    chapters=[]; pointset=set(points)
    for i,b in enumerate(blocks):
      if i in pointset:
        no=points.index(i)+1; ct=title_for(b,no)
        chapters.append({'number':no,'title':ct,'paragraph':i})
        out += [f'```chapter',f'chapter_number: {no}',f'chapter_title: {ct}',f'chapter_start_estimate: pending measured TTS',f'chapter_purpose: Major story transition derived from source paragraph {i+1}.',f'chapter_card_image_prompt: centered chapter card reading exactly "Chapter {no} - {ct}" using the episode visual style, concrete symbols from the following story beat, no other text', '```','',f'Chapter {no} - {ct}.','']
      out += [b,'']
    p.write_text('\n'.join(out),encoding='utf-8')
    (p.parent/'python'/'chapter_insert_manifest.json').write_text(json.dumps({'episode':n,'chapters':chapters,'source_modified_by':'add_chapters_direct.py'},indent=2),encoding='utf-8')
    print(f'[OK] EP{n:03d}: inserted {len(chapters)} chapter markers at paragraph boundaries')
if __name__=='__main__': main()

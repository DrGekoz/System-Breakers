import os, re, shutil, subprocess, tempfile
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers')
base=ROOT/'rhubarb-lip-sync'/'split node narrator lip sync refs'
items={
'M_idle': 'relaxed closed idle mouth, neutral expression',
'M_closed_pressed':'lips firmly pressed together for P B M sounds',
'M_neutral_consonant':'small natural mouth opening for ordinary consonants K G T D S Z N',
'M_smile_ee':'wide horizontal smile mouth for EE IY IH sounds',
'M_small_open_eh':'moderately open mouth for EH E schwa sounds',
'M_wide_open_ae':'wide vertically stretched open mouth for AE sounds',
'M_wide_open_aa':'maximum open jaw for stressed AH AA sounds',
'M_rounded_oh':'rounded open O mouth for O AW AO sounds',
'M_puckered_oo':'strongly pursed rounded lips for OO UW W sounds',
'M_fv':'upper teeth touching lower lip for F V sounds',
'M_th_voiced':'tongue visibly between teeth for voiced TH as in this',
'M_th_unvoiced':'tongue visibly between teeth for unvoiced TH as in think',
'M_sh':'slightly rounded forward lips for SH ZH sounds',
'M_ch':'tight rounded mouth for CH J sounds',
'M_l':'tongue raised behind upper teeth for L sounds',
'M_r':'slightly rounded retracted mouth for R sounds',
'M_nasal':'lightly closed nasal articulation for N NG sounds',
'M_back':'back-of-mouth articulation for K G NG sounds',
'M_teeth':'visible clenched teeth for rapid T D S Z consonants',
'M_breath':'open relaxed mouth for an audible breath or soft pause',
}
# Small motion alternates left/right across new states; only two rare states blink.
rare={'M_l':'eyes gently closed in a natural blink', 'M_th_voiced':'eyes gently closed in a natural blink'}
def movement(name):
    i=list(items).index(name)
    return ('head turned 3 percent left' if i % 2 == 0 else 'head turned 3 percent right')

def gen(ref,out,prompt,name):
    home=Path(tempfile.mkdtemp(prefix='codex-mouth-'))
    try:
        src=Path.home()/'.codex'
        for n in ('auth.json','config.toml'):
            if (src/n).exists(): shutil.copy2(src/n,home/n)
        env=os.environ.copy(); env['CODEX_HOME']=str(home)
        full=f"/imagegen Create ONE single clean cinematic 2D narrator reference image. Use the attached A mouth-state image as the sole identity, character, style, framing, lighting, clothing, hair, background, and resolution reference. Preserve everything exactly. Change ONLY the mouth articulation to: {prompt}. {rare.get(name,'')} {movement(name)} No text, no labels, no collage, no extra people, no alternate views, no watermark."
        p=subprocess.run([r'C:/nvm4w/nodejs/codex.cmd','exec','-s','danger-full-access','--skip-git-repo-check','-i',str(ref),'-'],input=full,text=True,capture_output=True,env=env,timeout=600)
        text=p.stdout+'\n'+p.stderr
        paths=re.findall(r'(?i)([A-Za-z]:[\\/][^\r\n" ]+\.png)',text)
        candidates=[]
        for x in paths:
            q=Path(x)
            if q.exists() and q.stat().st_size>10000: candidates.append(q)
        genroot=home/'generated_images'
        if genroot.exists(): candidates += [q for q in genroot.rglob('*.png') if q.stat().st_size>10000]
        if not candidates: raise RuntimeError(text[-2000:])
        shutil.copy2(max(set(candidates),key=lambda q:q.stat().st_mtime),out)
    finally: shutil.rmtree(home,ignore_errors=True)

for folder,stem in [('narration lip sync','narration_lip_sync_'),('narration quote lip sync','narration_quote_lip_sync_')]:
    d=base/folder; ref=d/(stem+'A.png')
    for name,desc in items.items():
        out=d/(stem+name+'.png')
        if out.exists(): print('[SKIP]',out); continue
        print('[GEN]',out)
        gen(ref,out,desc,name)
        print('[OK]',out,out.stat().st_size)

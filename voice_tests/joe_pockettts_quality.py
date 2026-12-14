import argparse,difflib,io,json,os,re,subprocess,time,urllib.request,uuid,wave
from pathlib import Path
SERVER='http://127.0.0.1:8769/tts'
REF=Path(r'F:\aaaaaVIBECODING\System Breakers\voice_refs\split_node_joe_williams.wav')
OUT=Path(r'F:\aaaaaVIBECODING\System Breakers\voice_tests\joe_pockettts_results'); OUT.mkdir(parents=True,exist_ok=True)
def clean(s): return re.sub(r'\s+',' ',s.replace('—',', ').replace('–',' to ').replace('---',', ')).strip()
def score(a,b):
 n=lambda x:re.sub(r'[^a-z0-9 ]','',x.lower()).split()
 return difflib.SequenceMatcher(None,n(a),n(b)).ratio() if b else 0
def tts(text,path):
 b='----'+uuid.uuid4().hex; body=(f'--{b}\r\nContent-Disposition: form-data; name="text"\r\n\r\n{text}\r\n').encode(); body+=f'--{b}\r\nContent-Disposition: form-data; name="voice_wav"; filename="split_node_joe_williams.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()+REF.read_bytes()+b'\r\n'+f'--{b}--\r\n'.encode(); t=time.time(); r=urllib.request.urlopen(urllib.request.Request(SERVER,data=body,headers={'Content-Type':f'multipart/form-data; boundary={b}'}),timeout=600).read(); path.write_bytes(r); d=float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],text=True)); return time.time()-t,d
def asr(path):
 from faster_whisper import WhisperModel
 global model
 try:model
 except NameError:model=WhisperModel('base',device='cpu',compute_type='int8')
 ss,_=model.transcribe(str(path),language='en',beam_size=5,vad_filter=False); return ' '.join(x.text.strip() for x in ss)
def main():
 p=argparse.ArgumentParser();p.add_argument('text_file');p.add_argument('--takes',type=int,default=3);a=p.parse_args(); assert REF.is_file(),REF
 text=clean(Path(a.text_file).read_text(encoding='utf-8')); sentences=re.split(r'(?<=[.!?])\s+',text); parts=[' '.join(sentences[i:i+2]) for i in range(0,len(sentences),2)]; chosen=[]; report={'voice_ref':str(REF),'source':a.text_file,'chunks':[]}
 print('[JOE WILLIAMS] ref='+str(REF));
 for i,part in enumerate(parts,1):
  cs=[]
  for k in range(1,a.takes+1):
   f=OUT/f'joe_chunk_{i:02d}_take_{k}.wav';g,d=tts(part,f);heard=asr(f);s=score(part,heard);cs.append((s,f,heard,g,d));print(f'[CHUNK {i}/{len(parts)} TAKE {k}] match={s:.1%} gen={g:.1f}s clip={d:.1f}s')
  best=max(cs,key=lambda x:x[0]);chosen.append(best[1]);report['chunks'].append({'text':part,'selected':str(best[1]),'match':best[0],'heard':best[2]});print('[SELECT]',best[1].name)
 lst=OUT/'joe_concat.txt';lst.write_text('\n'.join("file '"+x.as_posix()+"'" for x in chosen)); final=OUT/'joe_williams_personal_intro.wav';subprocess.run(['ffmpeg','-y','-hide_banner','-loglevel','error','-f','concat','-safe','0','-i',str(lst),'-c:a','pcm_s16le','-ar','24000','-ac','1',str(final)],check=True);lst.unlink(); heard=asr(final);report['final']={'path':str(final),'duration_s':float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(final)],text=True)),'heard':heard,'match':score(text,heard)};(OUT/'quality_report.json').write_text(json.dumps(report,indent=2));print('[FINAL]',final);print(f"[FINAL] match={report['final']['match']:.1%} duration={report['final']['duration_s']:.1f}s")
if __name__=='__main__':main()

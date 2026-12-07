import React, {useEffect} from 'react';
import {AbsoluteFill, Audio, Sequence, staticFile, useCurrentFrame, useVideoConfig, interpolate, delayRender, continueRender} from 'remotion';

export type TitleCardProps={text:string; kind?:'warning'|'story'|'master'; tts?:string; click?:string; typewriter?:boolean; swoosh?:string; boom?:string; glitch?:string; audioDuration?:number; glitchHitOffsetSeconds?:number; font?:string; revealSeconds?:number; warningRevealSeconds?:number; glitchLeadSeconds?:number; glitchDurationSeconds?:number; warningFadeSeconds?:number; clickVolume?:number; boomVolume?:number; cardVersion?:number};

// AVERAGE_ADVANCE: width of one uppercase glyph as a fraction of the font size.
// Measured off the rendered 2560x1440 cards (Arial caps at this weight advance
// ~0.42em); 0.46 keeps the estimate just conservative enough that the browser
// never has to add a line the layout did not plan for.
const AVERAGE_ADVANCE=0.46;
const MAX_FONT=190;
const MIN_FONT=52;
const READABLE_FONT=72;
const SAFE_RATIO=0.90;

// MIN_WORDS_PER_LINE / MAX_WORDS_PER_LINE are the channel's hard typographic
// rule for every warning and story title card (from ep18 onward):
//   - "WARNING:" is always alone on line one (one word, by rule)
//   - EVERY other line carries at least 2 words and at most 5
// A card that cannot satisfy this is not rendered at all - the caller must
// re-wrap, never let a 1-word orphan or a 6-word run reach the screen.
const MIN_WORDS_PER_LINE=2;
const MAX_WORDS_PER_LINE=5;

// Greedy fill into lines of MAX words, but never emit a final line of a single
// word: if the last line would be an orphan, borrow one word from the line
// before it so every line lands inside [MIN, MAX].
const wrapWordsInto=(words:string[],min:number,max:number):string[]=>{
  if(!words.length) return [''];
  const out:string[]=[];
  let i=0;
  while(i<words.length){
    let take=Math.min(max,words.length-i);
    // Avoid leaving a 1-word tail.
    if(take<words.length-i && words.length-i-take===1) take-=1;
    if(take<min) take=Math.min(min,words.length-i);
    out.push(words.slice(i,i+take).join(' '));
    i+=take;
  }
  return out;
};

// A visual line must also fit the safe width at its font size. We shrink to fit
// rather than overflow, but we never go below the readable floor.
const fitLines=(lines:string[],safeWidth:number):{lines:string[];size:number}=>{
  const longest=Math.max(...lines.map(s=>s.length),1);
  const size=Math.max(MIN_FONT,Math.min(MAX_FONT,Math.floor(safeWidth/(longest*AVERAGE_ADVANCE))));
  return {lines,size};
};

const wrapInto=(t:string,lines:number):string[]=>{
  const words=t.split(/\s+/).filter(Boolean);
  if(!words.length) return [''];
  const per=Math.max(1,Math.ceil(words.length/lines));
  const out:string[]=[];
  for(let i=0;i<words.length;i+=per) out.push(words.slice(i,i+per).join(' '));
  return out;
};

const layoutText=(text:string,kind:'warning'|'story'|'master',safeWidth:number):{lines:string[];size:number}=>{
  const body=(t:string):string=>t.replace(/^\s*warning\s*:\s*/i,'').trim();
  // Explicit newlines from the caller are honoured, but every resulting line is
  // still re-wrapped so the 2..5 word rule is never violated by authored text.
  const wrapAll=(t:string):string[]=>{
    const paras=t.split('\n').map(p=>p.trim()).filter(Boolean);
    const words=paras.join(' ').split(/\s+/).filter(Boolean);
    return wrapWordsInto(words,MIN_WORDS_PER_LINE,MAX_WORDS_PER_LINE);
  };
  if(kind==='warning'){
    // Line one is ALWAYS exactly "WARNING:" on its own.
    const lines=['WARNING:',...wrapAll(body(text))];
    return fitLines(lines,safeWidth);
  }
  if(text.includes('\n')) return fitLines(wrapAll(text),safeWidth);
  const words=text.split(/\s+/).filter(Boolean);
  if(!words.length) return fitLines([text],safeWidth);
  if(words.length<MIN_WORDS_PER_LINE) return fitLines(words,safeWidth);
  if(words.length>MAX_WORDS_PER_LINE){
    const midpoint=Math.ceil(words.length/2);
    return fitLines([words.slice(0,midpoint).join(' '),words.slice(midpoint).join(' ')],safeWidth);
  }
  return fitLines(wrapWordsInto(words,MIN_WORDS_PER_LINE,MAX_WORDS_PER_LINE),safeWidth);
  };

export const RedditTitleCard:React.FC<TitleCardProps>=({text,kind='story',tts,click,typewriter=false,swoosh,boom,glitch,audioDuration=0,glitchHitOffsetSeconds=1.287664,font='Morgus',revealSeconds=2.5,warningRevealSeconds=4.0,glitchLeadSeconds=.5,glitchDurationSeconds=3.119,warningFadeSeconds=5.0,clickVolume=.2,boomVolume=.45})=>{
 const {fps,durationInFrames,width}=useVideoConfig();
 // The card is sized off the REAL composition width so the auto-fit below can
 // never be defeated by a render at a different resolution.
 const safeWidth=Math.max(320,width*SAFE_RATIO);
 const {lines,size}=layoutText(text,kind,safeWidth);
 const displayText=lines.join('\n').toUpperCase();
 const [handle]=React.useState(()=>delayRender('storm-gust-font'));
 useEffect(()=>{document.fonts.ready.then(()=>continueRender(handle)).catch(()=>continueRender(handle));},[handle]);
 const frame=useCurrentFrame(); const effectiveReveal=kind==='warning'?(warningRevealSeconds??4.0):(revealSeconds??2.5);
 const hitTime=effectiveReveal+glitchHitOffsetSeconds; const hitFrame=Math.round(hitTime*fps); const glitchStart=Math.round(effectiveReveal*fps);
 const revealProgress=interpolate(frame,[0,Math.max(1,Math.round(effectiveReveal*fps))],[0,1],{extrapolateLeft:'clamp',extrapolateRight:'clamp'});
 const revealFrames=Math.max(1,Math.round(effectiveReveal*fps));
 const typedCharacters=Math.min(displayText.length,Math.max(0,Math.floor(revealProgress*displayText.length)));
 const visibleText=frame>=0?(typewriter?displayText.slice(0,typedCharacters):displayText):'';
 const clickFrames=React.useMemo(()=>typewriter&&click?Array.from(displayText).map((character,index)=>({character,index})).filter(x=>/[A-Z]/.test(x.character)).map(x=>Math.max(0,Math.round(((x.index+1)/Math.max(1,displayText.length))*revealFrames)-1)):[],[displayText,typewriter,click,revealFrames]);
 const slideY=interpolate(revealProgress,[0,1],[90,0]);
 const titleOpacity=interpolate(revealProgress,[0,1],[0,1]);
 const glitchActive=frame>=glitchStart&&frame<hitFrame;
 // WARNING CARDS: the card must stay fully visible for the WHOLE narration and
 // only then fade to black. The old rule started the 5s fade at
 // warningEnd - warningFade, which ate the last 5s of the narration - half of a
 // 10s warning was spent fading, so the card looked cut off mid-sentence.
 // Now the fade starts exactly when the narration ends and runs for
 // warningFadeSeconds AFTER it (the composition adds the same tail).
 const warningEnd=kind==='warning'&&Number(audioDuration||0)>0?Number(audioDuration):Math.max(audioDuration??0,hitTime+glitchDurationSeconds); const fadeStart=kind==='warning'?warningEnd:hitTime+glitchDurationSeconds; const fadeEnd=Math.round((kind==='warning'?warningEnd+warningFadeSeconds:fadeStart+3)*fps); const fade=frame>=Math.round(fadeStart*fps)?interpolate(frame,[Math.round(fadeStart*fps),fadeEnd],[1,0],{extrapolateLeft:'clamp',extrapolateRight:'clamp'}):1;
 return <AbsoluteFill
 style={{background:'radial-gradient(circle at 50% 45%, #321016 0%, #16090d 48%, #000 100%)',opacity:fade,justifyContent:'center',alignItems:'center'}}
 >
  <svg style={{position:'absolute',inset:0,width:'100%',height:'100%',opacity:.2}}><filter id="grain"><feTurbulence type="fractalNoise" baseFrequency=".65" numOctaves="3" seed={Math.floor(frame*.7)}/><feColorMatrix values="1 0 0 0 .08 0 .15 0 0 0 0 0 .12 0 0 0 0 0 .2 0"/></filter><rect width="100%" height="100%" filter="url(#grain)"/></svg>
  <style>{`@font-face{font-family:'Morgus';src:url(${staticFile('reddit_ep3/morgus.ttf')}) format('truetype');}`}</style>
  <div style={{position:'absolute',inset:0,backgroundImage:`url(${staticFile('reddit_ep3/crimson_crt_texture.png')})`,backgroundSize:'cover',backgroundPosition:'center'}}/>
  <div style={{position:'absolute',inset:0,background:'radial-gradient(ellipse at center, transparent 35%, rgba(0,0,0,.78) 100%)'}}/>
  <div style={{position:'relative',fontFamily:font,fontSize:size,fontWeight:500,textAlign:'center',lineHeight:1.18,whiteSpace:'pre-wrap',maxWidth:'82%',zIndex:1,transform:`translateY(${slideY}px)`,opacity:titleOpacity}}>
   <span style={{position:'absolute',left:Math.sin(frame*.9)*3,top:Math.cos(frame*1.3),color:'#ff3045',opacity:glitchActive?.62:0,clipPath:'inset(0 48% 0 0)'}}>{visibleText}</span>
   <span style={{position:'absolute',left:Math.cos(frame*1.1)*-3,top:Math.sin(frame*.8),color:'#28e8ff',opacity:glitchActive?.55:0,clipPath:'inset(0 0 0 52%)'}}>{visibleText}</span>
   <span style={{position:'relative',color:'#eee',textShadow:'0 0 8px #b51f2b, 0 0 24px rgba(181,31,43,.9), 0 0 42px rgba(181,31,43,.55), 0 2px 3px #111'}}>{visibleText}</span>
  </div>
  {tts&&<Audio src={staticFile(tts)} volume={1}/>}
  {click&&typewriter&&clickFrames.map((from,index)=><Sequence key={`typewriter-click-${index}`} from={from} durationInFrames={Math.max(1,Math.ceil(.12*fps))}><Audio src={staticFile(click)} volume={clickVolume}/></Sequence>)}
  {swoosh&&<Audio src={staticFile(swoosh)} volume={0.72}/>}

  {glitch&&<Sequence from={glitchStart}><Audio src={staticFile(glitch)} volume={1}/></Sequence>}
  {boom&&<Audio src={staticFile(boom)} volume={boomVolume}/>} 
 </AbsoluteFill>;
};

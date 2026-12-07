import React from 'react';
import {AbsoluteFill, Audio, OffthreadVideo, Sequence, staticFile, useCurrentFrame, useVideoConfig, interpolate} from 'remotion';
export type KeyWordCue={text:string;startSeconds:number;endSeconds:number};
export type KeyWordSfxEvent={cueIndex:number;text:string;effect:'swoosh'|'boom';startSeconds:number;asset:string;volume:number};
export type SynctoonEffectsProps={video:string; grainOpacity?:number; crtVignette?:number; scanlines?:number; speed?:number; vhsSpeed?:number; wobble?:number; keyWordCues?:KeyWordCue[]; keyWordSfxEvents?:KeyWordSfxEvent[]; keywordBlurPx?:number};
export const SynctoonEffects:React.FC<SynctoonEffectsProps>=({video,grainOpacity=.28,crtVignette=1.5,scanlines=1.5,speed=3,vhsSpeed=.75,wobble=.2,keyWordCues=[],keyWordSfxEvents=[],keywordBlurPx=10})=>{
 const f=useCurrentFrame(); const {fps}=useVideoConfig(); const frameTime=(seconds:number)=>Math.round(seconds*fps)/fps; const wob=Math.sin(f/4*vhsSpeed)*wobble;
 const t=f/fps, valid=keyWordCues.filter(c=>c.text&&Number.isFinite(c.startSeconds)&&Number.isFinite(c.endSeconds)&&c.endSeconds>c.startSeconds).slice(0,4);
 const first=valid[0], fourth=valid[3];
 const firstStart=first?frameTime(first.startSeconds):0, fourthStart=fourth?frameTime(fourth.startSeconds):0, fourthEnd=fourth?frameTime(fourth.endSeconds):0;
 const blur=first&&fourth&&t>=firstStart&&t<=fourthEnd+.35?interpolate(t,[firstStart,Math.min(firstStart+.45,fourthStart),fourthEnd,fourthEnd+.35],[0,keywordBlurPx,keywordBlurPx,0],{extrapolateLeft:'clamp',extrapolateRight:'clamp'}):0;
 const fourthActive=!!fourth&&t>=fourthStart&&t<=fourthEnd+.35;
 const active=valid.filter((c,i)=>i===3?fourthActive:i<3&&t>=frameTime(c.startSeconds)&&(!fourth||t<fourthStart));
 const positions=['14%','50%','86%'];
 const sfx=keyWordSfxEvents.filter(e=>(e.effect==='swoosh'||e.effect==='boom')&&e.asset&&Number.isFinite(e.startSeconds)&&Number.isFinite(e.volume));
 return <AbsoluteFill style={{background:'#000'}}>
  <style>{`@font-face{font-family:'Morgus';src:url(${staticFile('reddit_ep3/morgus.ttf')}) format('truetype');}`}</style>
  <OffthreadVideo src={staticFile(video)} style={{width:'100%',height:'100%',objectFit:'cover',transform:`translateX(${wob}px)`,filter:`url(#sharpen) blur(${blur}px)`}}/>
  {active.map(c=>{const idx=valid.indexOf(c); if(fourthActive&&idx<3)return null; const startAt=frameTime(c.startSeconds), endAt=frameTime(c.endSeconds); const fadeInEnd=Math.min(startAt+.12,endAt); const opacity=idx===3?(t<fadeInEnd?Math.max(0,(t-startAt)/Math.max(.001,fadeInEnd-startAt)):t<=endAt?1:interpolate(t,[endAt,endAt+.35],[1,0],{extrapolateLeft:'clamp',extrapolateRight:'clamp'})):1; return <div key={`${idx}-${c.text}`} style={{position:'absolute',top:idx===3?'50%':positions[idx],left:'50%',transform:'translate(-50%,-50%)',width:'90%',textAlign:'center',fontFamily:'Morgus',fontWeight:900,fontSize:'clamp(52px,8vw,150px)',lineHeight:1.05,color:'#fff',textShadow:'0 4px 16px #000,0 0 32px #000',opacity,zIndex:5}}>{c.text}</div>;})}
  {sfx.map((event,i)=><Sequence key={`keyword-sfx-${event.cueIndex}-${event.effect}-${i}`} from={Math.max(0,Math.round(event.startSeconds*fps))}><Audio src={staticFile(event.asset)} volume={event.volume}/></Sequence>)}
  <AbsoluteFill style={{pointerEvents:'none'}}>
   <svg width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none">
    <defs>
     <filter id="sharpen"><feConvolveMatrix order="3" kernelMatrix="0 -1 0 -1 5 -1 0 -1 0" preserveAlpha="true"/></filter>
     <filter id="grain"><feTurbulence type="fractalNoise" baseFrequency=".8" numOctaves="3" seed={Math.floor(f*speed)}/></filter>
     <radialGradient id="vignette"><stop offset="48%" stopColor="#000" stopOpacity="0"/><stop offset="100%" stopColor="#000" stopOpacity={Math.min(1,crtVignette*.5)}/></radialGradient>
    </defs>
    <rect width="100" height="100" filter="url(#grain)" opacity={grainOpacity}/>
    <rect width="100" height="100" fill="url(#vignette)"/>
    <rect x="0" y="0" width="100" height="100" fill="none" stroke="#000" strokeWidth=".5" opacity=".22"/>
   </svg>
  </AbsoluteFill>
 </AbsoluteFill>;
};

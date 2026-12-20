(() => {
"use strict";
const track=document.getElementById("ambrel-track");
const stage=document.querySelector(".ambrel-stage");
const canvas=document.getElementById("fibre-canvas");
if(!track||!stage||!canvas)return;
const panels=[...stage.querySelectorAll("[data-story-panel]")];
const progressBar=document.getElementById("ambrel-progress-bar");
const reduced=window.matchMedia("(prefers-reduced-motion: reduce)");
const clamp=(v,a=0,b=1)=>Math.min(b,Math.max(a,v));
const mix=(a,b,t)=>a+(b-a)*t;
const smooth=(a,b,x)=>{const t=clamp((x-a)/(b-a));return t*t*(3-2*t);};
const random=s=>{const n=Math.sin(s*127.1+311.7)*43758.5453;return n-Math.floor(n);};
const strandCount=260,segmentCount=40,verticesPerSegment=6,floatsPerVertex=7;
const vertexData=new Float32Array(strandCount*segmentCount*verticesPerSegment*floatsPerVertex);
const seeds=Array.from({length:strandCount},(_,i)=>({
 side:random(i+1)*2-1,phase:random(i+11)*Math.PI*2,angle:random(i+31)*Math.PI*2,
 width:.55+random(i+51)*1.15,brightness:.52+random(i+71)*.9,depth:random(i+91)
}));
let gl=null,program=null,buffer=null,contextReady=false,contextAttempted=false;
let width=1,height=1,dpr=1,mobile=false,activeStrands=strandCount,activeSegments=segmentCount;
let target=0,current=0,lastTime=0,raf=0,visible=true;

const vs=`#version 300 es
in vec2 aPosition; in float aEdge; in vec4 aColour;
out float vEdge; out vec4 vColour;
void main(){gl_Position=vec4(aPosition,0.,1.);vEdge=aEdge;vColour=aColour;}`;
const fs=`#version 300 es
precision highp float; in float vEdge; in vec4 vColour; out vec4 outColor;
void main(){float body=exp(-vEdge*vEdge*2.4);float core=exp(-vEdge*vEdge*14.);
float intensity=(body*.32+core*.78)*vColour.a;
vec3 mapped=vec3(1.)-exp(-vColour.rgb*intensity*.95);
mapped=pow(max(mapped,vec3(0.)),vec3(.4545));outColor=vec4(mapped*intensity,intensity);}`;

function compile(type,source){
 const shader=gl.createShader(type);gl.shaderSource(shader,source);gl.compileShader(shader);
 if(!gl.getShaderParameter(shader,gl.COMPILE_STATUS)){
  const info=gl.getShaderInfoLog(shader)||"Shader compilation failed";gl.deleteShader(shader);throw Error(info);
 }
 return shader;
}
function initGL(){
 if(contextReady)return true;contextAttempted=true;
 try{
  gl=canvas.getContext("webgl2",{alpha:true,antialias:false,depth:false,stencil:false,powerPreference:"low-power",premultipliedAlpha:false});
  if(!gl)throw Error("WebGL2 unavailable");
  const v=compile(gl.VERTEX_SHADER,vs),f=compile(gl.FRAGMENT_SHADER,fs);
  program=gl.createProgram();gl.attachShader(program,v);gl.attachShader(program,f);gl.linkProgram(program);gl.deleteShader(v);gl.deleteShader(f);
  if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program)||"Program link failed");
  buffer=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,buffer);gl.bufferData(gl.ARRAY_BUFFER,vertexData.byteLength,gl.DYNAMIC_DRAW);
  const p=gl.getAttribLocation(program,"aPosition"),e=gl.getAttribLocation(program,"aEdge"),c=gl.getAttribLocation(program,"aColour");
  if(p<0||e<0||c<0)throw Error("Shader attributes unresolved");
  gl.useProgram(program);gl.enableVertexAttribArray(p);gl.enableVertexAttribArray(e);gl.enableVertexAttribArray(c);
  gl.vertexAttribPointer(p,2,gl.FLOAT,false,floatsPerVertex*4,0);
  gl.vertexAttribPointer(e,1,gl.FLOAT,false,floatsPerVertex*4,8);
  gl.vertexAttribPointer(c,4,gl.FLOAT,false,floatsPerVertex*4,12);
  gl.disable(gl.DEPTH_TEST);gl.enable(gl.BLEND);gl.blendFunc(gl.ONE,gl.ONE);gl.clearColor(0,0,0,0);
  contextReady=true;canvas.hidden=false;stage.classList.remove("fibre-webgl-fallback");stage.classList.add("fibre-webgl-ready");resize();return true;
 }catch(_error){
  contextReady=false;canvas.hidden=true;stage.classList.remove("fibre-webgl-ready");stage.classList.add("fibre-webgl-fallback");return false;
 }
}
function resize(){
 width=Math.max(1,innerWidth);height=Math.max(1,innerHeight);
 mobile=matchMedia("(max-width: 820px), (max-aspect-ratio: 1/1)").matches;
 dpr=Math.min(devicePixelRatio||1,mobile?1.15:1.6);
 activeStrands=mobile?118:strandCount;activeSegments=mobile?22:segmentCount;
 canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);
 if(gl&&contextReady)gl.viewport(0,0,canvas.width,canvas.height);
}
function fan(s,t,tau,time){
 const spread=mix(.48,1.02,smooth(2.1,4.4,tau));
 return {x:1.03-t*(.56+s.depth*.08)+Math.sin(t*5+s.phase)*.012*t,
 y:(mobile ? 0.37 : 0.52)+s.side*spread*t*.82+Math.sin(t*(3.2+s.depth*1.8)+s.phase-time*1.4)*(.012+.066*smooth(3.1,4.8,tau))*t+.09*t*t+s.depth*.035*t};
}
function wall(s,t,tau,time){
 const depth=mix(.82,1.16,s.depth);
 return {x:1.02-t*(.48+s.depth*.07)+Math.sin(t*4.8+s.phase)*.014*depth,
 y:.08+t*.84+s.side*.027+Math.sin(t*7.4+s.phase-time*.82)*.022*depth};
}
function brush(s,t,tau,time){
 const split=smooth(6.7,9.6,tau),nodeX=mix(.62,1.05,split),nodeY=mix(.51,.20,split);
 const spread=mix(.64,1.72,split),droop=mix(1.48,.12,smooth(6.9,9.4,tau));
 return {x:nodeX-t*(1.22+.12*s.depth),y:nodeY+s.side*spread*t*.42+droop*t*t*.075+Math.sin(t*4.4+s.phase-time*1.45)*.044*t};
}
function beam(s,t,tau,time){
 const roll=mix(0,-.55,smooth(9,12,tau)),radius=.045+.29*Math.sin(Math.PI*t)*(.7+.3*s.depth),local=s.side*radius;
 return {x:.52+.14*smooth(9,10.5,tau)-.16*smooth(10.5,12,tau)-t*1.30+Math.sin(roll)*local,
 y:.50+Math.cos(roll)*local+Math.sin(t*5.2+s.phase-time)*.016};
}
function hourglass(s,t,tau,time){
 const angle=s.angle+t*mix(.55,3.15,smooth(12.2,14.8,tau))+time*.018;
 const radius=.085+Math.pow(Math.abs(t*2-1),.78)*.9,pulse=1+Math.sin(time*.65+s.phase)*.008;
 return {x:.51+Math.cos(angle)*radius*pulse,y:.50+Math.sin(angle)*radius*.59*pulse};
}
function tube(s,t,tau,time){
 const u=t*Math.PI*2,x=.48+.34*Math.sin(u)+.18*Math.sin(2*u+.6),y=.50+.24*Math.cos(u)-.16*Math.cos(2*u+.4);
 const a=s.angle+Math.sin(time+s.phase)*.025,r=mix(.052,.032,smooth(17.1,18.6,tau)),depth=.83+s.depth*.17;
 return {x:x+Math.cos(a)*r*depth,y:y+Math.sin(a)*r*.76*depth};
}
function iris(s,t,tau){
 const r=mix(.035,.94,smooth(18.35,20.4,tau))*t;
 return {x:.5+Math.cos(s.angle)*r,y:.45+Math.sin(s.angle)*r*.82};
}
function sample(s,t,tau,time){
 let p=fan(s,t,tau,time),q=wall(s,t,tau,time),w=smooth(1.65,4.25,tau);p.x=mix(p.x,q.x,w);p.y=mix(p.y,q.y,w);
 q=brush(s,t,tau,time);w=smooth(4.55,7.25,tau);p.x=mix(p.x,q.x,w);p.y=mix(p.y,q.y,w);
 q=beam(s,t,tau,time);w=smooth(8.75,10.55,tau);p.x=mix(p.x,q.x,w);p.y=mix(p.y,q.y,w);
 q=hourglass(s,t,tau,time);w=smooth(12.25,14.25,tau);p.x=mix(p.x,q.x,w);p.y=mix(p.y,q.y,w);
 q=tube(s,t,tau,time);w=smooth(15.7,17.2,tau);p.x=mix(p.x,q.x,w);p.y=mix(p.y,q.y,w);
 q=iris(s,t,tau);w=smooth(18.35,19.8,tau);p.x=mix(p.x,q.x,w);p.y=mix(p.y,q.y,w);
 return p;
}
function writeVertex(o,x,y,edge,rgb,a){
 vertexData[o]=x;vertexData[o+1]=y;vertexData[o+2]=edge;
 vertexData[o+3]=rgb[0];vertexData[o+4]=rgb[1];vertexData[o+5]=rgb[2];vertexData[o+6]=a;
}
function render(progress,now){
 if(!contextReady||!gl)return;
 const time=now*.001,tau=progress*22.6,aspect=width/height,toClip=p=>[p.x*2-1,1-p.y*2];
 const gold=[.82*.82,.66*.66,.39*.39],light=[.97*.97,.90*.90,.77*.77],deep=[.65*.65,.43*.43,.21*.21];
 const fade=1-smooth(.84,.96,progress)*.92;let cursor=0;
 for(let i=0;i<activeStrands;i++){
  const s=seeds[i],depth=mix(.68,1.12,s.depth),alpha=(.22+s.brightness*.25)*depth*fade;
  const colour=s.depth>.76?deep:(s.depth>.48?gold:light),rgb=colour.map((v,k)=>mix(v,gold[k],s.depth*.24));
  const reveal=smooth(.015+s.phase*.0015,.19+s.phase*.0015,progress),end=mix(.52+s.depth*.2,1,reveal);
  let previous=sample(s,0,tau,time);
  for(let j=0;j<activeSegments;j++){
   const t0=j/activeSegments*end,t1=(j+1)/activeSegments*end,next=sample(s,t1,tau,time);
   const a=toClip(previous),b=toClip(next),dx=(b[0]-a[0])*aspect,dy=b[1]-a[1],len=Math.max(.00001,Math.hypot(dx,dy));
   const nx=-dy/len/aspect,ny=dx/len,half=(.00075+s.width*.00062)*mix(.78,1.18,s.depth),ax=nx*half,ay=ny*half;
   const tip=.58+.42*smooth(end-.09,end,t1),fadeIn=smooth(0,.045,t0),aValue=alpha*tip*fadeIn;
   const vertices=[[a[0]+ax,a[1]+ay,-1],[a[0]-ax,a[1]-ay,1],[b[0]+ax,b[1]+ay,-1],[b[0]+ax,b[1]+ay,-1],[a[0]-ax,a[1]-ay,1],[b[0]-ax,b[1]-ay,1]];
   for(const v of vertices){writeVertex(cursor,v[0],v[1],v[2],rgb,aValue);cursor+=floatsPerVertex;}
   previous=next;
  }
 }
 gl.clear(gl.COLOR_BUFFER_BIT);gl.useProgram(program);gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
 gl.bufferSubData(gl.ARRAY_BUFFER,0,vertexData.subarray(0,cursor));gl.drawArrays(gl.TRIANGLES,0,cursor/floatsPerVertex);
}
function envelope(p,start,end,feather){
 return clamp(smooth(start,start+feather,p)*(1-smooth(end-feather,end,p)));
}
function setPanel(name,opacity){
 const panel=panels.find(x=>x.dataset.storyPanel===name);if(!panel)return;
 const shown=opacity>.015,active=opacity>.88;
 panel.setAttribute("aria-hidden",shown?"false":"true");panel.inert=!active;
 panel.style.opacity=String(opacity);panel.style.visibility=shown?"visible":"hidden";
 panel.style.pointerEvents=active?"auto":"none";
 const offset=(1-opacity)*24;
 if(name==="dashboard"){
  panel.style.transform="translate3d(-50%,"+((1-opacity)*64)+"vh,0) perspective(1400px) rotateX("+((1-opacity)*42)+"deg) scale("+(0.94+opacity*.06)+")";
 }else if(panel.classList.contains("story-centered")){
  panel.style.transform=mobile?"translate3d(0,"+offset+"px,0)":"translate3d(-50%,calc(-50% + "+offset+"px),0)";
 }else{
  panel.style.transform=mobile?"translate3d(0,"+offset+"px,0)":"translate3d(0,calc(-50% + "+offset+"px),0)";
 }
}
function animatePanels(p){
 const states={
  hero:1-smooth(.135,.175,p),data:envelope(p,.115,.295,.035),
  brush:envelope(p,.265,.445,.035),beam:envelope(p,.415,.595,.035),
  hourglass:envelope(p,.565,.745,.035),iris:envelope(p,.715,.875,.035),
  dashboard:smooth(.835,.965,p)
 };
 Object.entries(states).forEach(([name,value])=>setPanel(name,value));
 stage.classList.toggle("dashboard-arrived",states.dashboard>.985);
}
function updateScroll(){target=clamp(scrollY/Math.max(1,track.offsetHeight-innerHeight));}
function stop(){if(raf)cancelAnimationFrame(raf);raf=0;}
function start(){if(!raf&&visible&&!document.hidden&&!reduced.matches)raf=requestAnimationFrame(frame);}
function frame(now){
 raf=0;if(!visible||document.hidden||reduced.matches)return;
 const dt=Math.min(64,now-(lastTime||now));lastTime=now;
 current+=(target-current)*(1-Math.exp(-dt/125));if(Math.abs(current-target)<.0001)current=target;
 if(progressBar)progressBar.style.transform="scaleX("+clamp(current)+")";
 animatePanels(current);render(current,now);raf=requestAnimationFrame(frame);
}
function reducedMode(){
 const on=reduced.matches;stage.classList.toggle("fibre-reduced-motion",on);track.classList.toggle("fibre-reduced-motion-track",on);
 if(on){
  stop();canvas.hidden=true;stage.classList.remove("fibre-webgl-ready");
  panels.forEach(p=>{p.style.removeProperty("opacity");p.style.removeProperty("visibility");p.style.removeProperty("transform");p.style.removeProperty("pointer-events");p.setAttribute("aria-hidden","false");p.inert=false;});
  stage.classList.add("dashboard-arrived");return;
 }
 panels.forEach(p=>{p.style.removeProperty("opacity");p.style.removeProperty("visibility");p.style.removeProperty("transform");p.style.removeProperty("pointer-events");const hero=p.dataset.storyPanel==="hero";p.setAttribute("aria-hidden",hero?"false":"true");p.inert=!hero;});
 stage.classList.remove("dashboard-arrived");if(!contextAttempted)initGL();else if(contextReady)canvas.hidden=false;
 updateScroll();current=target;animatePanels(current);start();
}
canvas.addEventListener("webglcontextlost",e=>{e.preventDefault();contextReady=false;canvas.hidden=true;stage.classList.remove("fibre-webgl-ready");stage.classList.add("fibre-webgl-fallback");});
canvas.addEventListener("webglcontextrestored",()=>{contextAttempted=false;initGL();start();});
window.addEventListener("scroll",updateScroll,{passive:true});
window.addEventListener("resize",()=>{resize();updateScroll();},{passive:true});
document.addEventListener("visibilitychange",()=>document.hidden?stop():start());
reduced.addEventListener?.("change",reducedMode);
if("IntersectionObserver"in window){
 const observer=new IntersectionObserver(entries=>{visible=entries.some(e=>e.isIntersecting);visible?start():stop();},{threshold:.01});
 observer.observe(track);
}
resize();
if(reduced.matches)reducedMode();else{initGL();updateScroll();current=target;animatePanels(current);start();}
window.addEventListener("pagehide",()=>{stop();if(gl&&contextReady){gl.deleteBuffer(buffer);gl.deleteProgram(program);}},{once:true});
})();

"use strict";
/* SGS · 开战 / 大捷 / 惜败   |   Transparent standalone lettering, no game dependencies.
   const fx = SGSLetterFX.create(canvas); fx.draw("start", seconds); fx.draw("win", seconds); fx.draw("lose", seconds);
   Or use fx.play(kind) for a fire-and-forget visual. Audio is separate. */
(function (root) {
'use strict';
const TAU = Math.PI * 2, W = 820, H = 430;
const clamp = v => Math.max(0, Math.min(1,v));
const norm = (t,a,b) => clamp((t-a)/(b-a));
function ss(t,a,b) {const u=norm(t,a,b);return u*u*(3-2*u)}
const easeOut = u => 1-Math.pow(1-u,3);
function rand(seed) {
  return () => {seed = (Math.imul(1664525,seed)+1013904223)>>>0;return seed/4294967296};
}
function sheet(w,h) { const c=document.createElement('canvas');c.width=w;c.height=h;return c }
const timing=Object.freeze({
  start:Object.freeze({duration:1.60,first:.06,second:.49,fade:1.085,clear:1.48}),
  win:  Object.freeze({duration:2.56,first:.165,second:.326,fade:1.47,clear:1.99}),
  lose: Object.freeze({duration:2.32,first:.082,second:.391,fade:1.405,clear:1.92})
});
// Original brush skeletons. Each control point gives x, y and nib width.
// Coordinates extend outside the square em, allowing the strokes to overlap.
const glyph = {
 '惜':[
  [[22,81,.8],[18,101,9],[7,121,22],[-2,141,15],[-7,147,.2]],
  [[59,69,1],[73,77,13],[84,89,17],[85,100,.4]],
  [[38,4,.4],[52,12,20],[59,25,28],[55,76,22],[52,130,24],[50,197,28],[46,231,14],[42,255,.5],[40,212,.2]],
  [[85,72,.5],[97,70,12],[136,59,15],[197,42,18],[221,38,21],[235,42,.3],[211,45,.2]],
  [[102,16,.7],[116,25,18],[122,41,23],[131,97,15],[134,113,.3]],
  [[183,-7,.1],[195,2,19],[196,21,26],[181,66,19],[163,103,4],[160,108,.1]],
  [[62,129,.4],[78,125,15],[116,114,20],[189,96,17],[231,88,23],[253,89,11],[261,93,.2],[232,94,.2]],
  [[95,140,1],[106,152,23],[110,199,21],[111,228,11],[108,239,1]],
  [[105,149,1],[143,136,12],[187,125,21],[204,123,25],[211,132,27],[204,165,24],[196,204,26],[189,226,16],[179,206,1]],
  [[114,181,1],[139,172,13],[166,167,16],[172,169,1],[156,172,.4]],
  [[106,222,.6],[130,214,14],[163,206,19],[189,205,10],[196,208,.4]]
 ],
 '败':[
  [[8,52,1],[20,63,16],[23,77,22],[21,121,18],[18,159,9],[15,165,.6]],
  [[16,62,1],[41,54,13],[78,38,22],[95,41,26],[98,54,25],[92,104,22],[85,139,17],[78,151,.6],[76,126,.5]],
  [[49,74,.4],[59,87,16],[60,100,23],[48,156,23],[28,196,17],[-14,239,.1]],
  [[55,156,.5],[71,165,17],[88,182,21],[90,198,2],[80,191,.2]],
  [[151,-8,.4],[165,4,18],[161,25,27],[141,67,23],[119,101,16],[93,127,.3]],
  [[135,82,.5],[160,77,13],[193,63,19],[231,49,24],[248,50,11],[256,53,.4],[223,56,.3]],
  [[188,73,1],[196,86,18],[192,104,28],[174,139,25],[146,177,20],[107,211,13],[55,239,.1]],
  [[107,104,.4],[124,119,11],[162,154,21],[204,189,29],[234,206,37],[259,212,26],[291,214,.3],[251,202,.2]]
 ],

 '开':[
  [[38,53,1],[49,55,12],[64,54,20],[105,44,19],[160,26,23],[183,20,30],[201,22,15],[209,26,1],[175,35,2]],
  [[-32,148,1],[-11,146,7],[13,144,23],[47,133,26],[110,111,19],[176,94,20],[218,84,28],[238,85,19],[249,91,1],[199,97,2]],
  [[76,59,1],[89,68,22],[91,84,31],[84,116,30],[73,154,26],[57,186,20],[31,218,11],[-14,250,.1]],
  [[147,38,1],[163,48,21],[168,64,33],[162,94,28],[159,148,29],[159,200,33],[155,234,20],[148,260,2],[144,209,1]]
 ],
 '战':[
  [[41,28,1],[53,34,17],[59,47,24],[55,70,21],[53,107,16],[50,119,2]],
  [[53,76,5],[74,66,15],[93,58,19],[108,61,.5],[73,75,.5]],
  [[9,124,1],[17,131,14],[23,142,20],[29,179,18],[32,196,2]],
  [[17,130,3],[55,117,15],[83,105,21],[98,110,25],[92,125,18],[76,160,14],[70,166,1]],
  [[23,179,2],[43,173,18],[80,162,20],[94,165,1]],
  [[83,103,1],[122,87,13],[178,66,19],[219,50,19],[232,53,.6],[191,67,.4]],
  [[118,-6,1],[137,3,16],[146,16,27],[146,57,25],[151,104,27],[171,160,29],[199,195,33],[231,217,34],[243,218,22],[247,198,11],[251,153,.2]],
  [[193,87,1],[202,99,24],[193,120,32],[173,144,27],[145,172,19],[99,204,10],[43,228,1]],
  [[176,1,1],[196,8,21],[210,23,23],[213,34,1],[187,23,1]]
 ],
 '大':[
  [[-23,131,1],[1,131,10],[21,128,29],[76,108,25],[145,85,20],[197,70,27],[225,69,22],[237,75,1],[203,78,.5]],
  [[101,0,1],[121,10,24],[131,24,37],[124,67,34],[111,115,33],[91,156,28],[64,190,22],[27,218,12],[-18,241,.5]],
  [[118,100,1],[130,122,12],[155,151,22],[189,185,33],[207,199,35],[231,208,24],[257,211,.5],[216,196,.6]]
 ],
 '捷':[
  [[-6,106,.5],[9,102,15],[59,78,20],[78,75,2]],
  [[33,26,1],[48,35,19],[51,50,26],[46,108,20],[44,168,26],[40,203,25],[34,217,18],[5,188,1]],
  [[-12,170,1],[-4,162,19],[13,150,26],[50,125,16],[85,95,.2]],
  [[77,59,.2],[90,57,14],[145,40,15],[200,22,22],[219,25,1]],
  [[138,-15,1],[153,-9,17],[157,4,26],[150,44,20],[144,94,17],[139,135,6]],
  [[94,85,2],[144,70,11],[188,57,16],[201,61,22],[192,81,19],[179,119,12],[176,123,1]],
  [[74,118,.5],[94,113,13],[185,87,15],[229,78,21],[245,81,.4]],
  [[95,140,.6],[114,135,14],[174,117,19],[198,118,.7]],
  [[142,126,1],[150,139,23],[148,170,22],[149,196,15],[152,208,1]],
  [[150,167,1],[169,157,14],[193,148,19],[211,148,.8],[179,159,.7]],
  [[97,151,1],[107,157,18],[104,174,23],[84,210,16],[56,245,.5]],
  [[101,174,.3],[132,191,14],[167,205,24],[203,215,33],[237,219,28],[290,211,.2],[229,205,.5]]
 ]};
function sample(nodes) {
  const a=[];
  for(let i=0;i<nodes.length-1;i++){
    const b=nodes[i],c=nodes[i+1],p=nodes[i-1]||b,d=nodes[i+2]||c;
    const n=Math.ceil(Math.hypot(b[0]-c[0],b[1]-c[1])*.9)+1;
    for(let j=0;j<n;j++){
      let t=j/n;
      a.push(b.map((v,k)=>v+.5*t*(c[k]-p[k]+t*(2*p[k]-5*v+4*c[k]-d[k]+t*(3*(v-c[k])+d[k]-p[k])))));
    }
  }
  a.push(nodes[nodes.length-1]);
  return a.map(([x,y,w],i)=>{
    const p=a[Math.max(i-2,0)],q=a[Math.min(i+2,a.length-1)];
    const ang=Math.atan2(q[1]-p[1],q[0]-p[0]);
    return {x,y,w:Math.max(.25,w),nx:-Math.sin(ang),ny:Math.cos(ang)};
  })
}
function stroke(g,pts,r,amount=1){
  const a=sample(pts),l=a.length;
  const edge=(p,u,spread=0)=>[p.x+p.nx*(p.w*u+spread),p.y+p.ny*(p.w*u+spread)];
  const line=(arr,w,alpha)=>{
    g.globalAlpha=alpha;g.lineWidth=w;g.beginPath();for(let v of arr) g.lineTo(...v);g.stroke()
  };
  g.fillStyle=g.strokeStyle='#000';
  g.beginPath();
  for(let side of [1,-1]){
    let fuzz=0;
    for(let i=0;i<l;i++){
      fuzz=.68*fuzz+(r()-.5)*1.18;
      const p=a[side>0?i:l-i-1];
      g.lineTo(...edge(p,.485*side,fuzz));
    }
  }
  g.closePath();g.fill();
  for(let j=0;j<26*amount;j++){
    let u=(r()>.5?1:-1)*(.38+r()*.25);
    let first=Math.floor(r()*.58*l);
    let end=Math.min(l,first+Math.floor((.19+.72*r())*l));
    const k=r()*7;
    line(a.slice(first,end).map((p,i)=>edge(p,u+.03*Math.sin(i*.049+k),r()*.55)),.23+r()*1.25,.2+r()*.76);
  }
  // Dry bristle tracks are carved only into this stroke.
  g.globalCompositeOperation='destination-out';
  for(let j=0;j<16*amount;j++){
    const u=(r()-.5)*1.05;
    const first=Math.floor(l*(r()>.35?.46+.49*r():.36*r()));
    const end=Math.min(l,first+Math.floor((.09+.41*r())*l));
    const k=r()*5;
    line(a.slice(first,end).map((p,i)=>edge(p,u+Math.sin(i*.051+k)*.065,(r()-.5)*.67)),.26+r()**3*1.59,.29+r()*.69);
  }
  g.globalCompositeOperation='source-over';g.globalAlpha=1;
}
function grained(mask,color,seed){
  const out=sheet(mask.width,mask.height),g=out.getContext('2d'),r=rand(seed);
  const finishes={
    slate:['#667782','#394955','#283641','#18202a','#3f4e55'],
    ash:['#58696e','#2d3741','#232e38','#29292c','#502f2d'],
    ink:['#312824','#0d0b0a','#16120f','#040303','#352c27'],
    red:['#73190d','#cd3419','#ac1d0e','#80130b','#56170d'],
    gold:['#69330f','#ce7620','#ffcf67','#b96616','#743508']
  };
  g.drawImage(mask,0,0);g.globalCompositeOperation='source-in';
  const grad=g.createLinearGradient(0,out.height*.11,out.width*.098,out.height*.88);
  finishes[color].forEach((v,i)=>grad.addColorStop(i/4,v));
  g.fillStyle=grad;g.fillRect(0,0,out.width,out.height);
  g.globalCompositeOperation='source-atop';
  if(color==='gold'){
    for (let j=0;j<4700;j++){
      let x=r()*out.width,y=r()*out.height;
      g.fillStyle=r()<.58?'rgba(255,239,155,.35)':'rgba(89,36,4,.18)';
      g.fillRect(x,y,.53+r()*4,.52+r()*2.5);
    }
  }
  g.globalCompositeOperation='source-over';
  return out
}
const atlas=new Map();
function bake(ch,color) {
  if(atlas.has(ch))return atlas.get(ch);
  const mask=sheet(780,720),tmp=sheet(780,720),g=mask.getContext('2d'),s=tmp.getContext('2d');
  const r=rand(ch.charCodeAt(0));
  s.setTransform(2,0,-.182,2,141,127);
  for(const seg of glyph[ch]){
    s.clearRect(-120,-69,610,421);
    stroke(s,seg,r);
    g.drawImage(tmp,0,0);
  }
  const face=grained(mask,color,ch.charCodeAt(0)+11);
  const plate=sheet(mask.width,mask.height),p=plate.getContext('2d');
  // A fine paper keyline gives a readable edge on dark and pale tables alike.
  const rim=sheet(780,720),q=rim.getContext('2d');
  q.drawImage(mask,0,0);q.globalCompositeOperation='source-in';
  q.fillStyle=color==='gold'?'#632805':'rgba(255,248,227,.69)';q.fillRect(0,0,780,720);
  for(let i=0;i<8;i++){
    const a=TAU*i/8,z=color==='gold'?2.5:1.3;
    p.drawImage(rim,Math.cos(a)*z,Math.sin(a)*z+(color==='gold'?1.6:.6))
  }
  if(color==='gold'){
    p.drawImage(rim,0,3.8);
    q.fillStyle='#ffeda3';q.fillRect(0,0,780,720);
    p.drawImage(rim,-.6,-1.6);
  }
  p.drawImage(face,0,0);
  const res={plate,mask:plate};atlas.set(ch,res);return res;
}

const info={start:[['开','ink'],['战','red']],win:[['大','gold'],['捷','gold']],lose:[['惜','slate'],['败','ash']]};
const seeds=rand(742638);
const sparks=Array.from({length:120},(_,i)=>{
  const u=seeds();
  return {side:i%2?1:-1,angle:(seeds()-.5)*2.21,dist:65+u*157,rad:.49+seeds()**3*4.6,
          f:seeds(),tilt:seeds()*6,drift:seeds(),lag:.067*seeds(),lift:seeds()};
});
function drops(g,id,time,win,power=1){
  const side=id===0?-1:1;
  for(let i=0;i<(win?100:60);i++){
    const pt=sparks[i];if(pt.side!==side)continue;
    const t=time-pt.lag;if(t<=0)continue;
    const u=norm(t,0,win?1.37:1.075);
    if(u>=1)continue;
    const dist=pt.dist*(.16+.76*easeOut(norm(t,0,.16+pt.f*.36))+.08*u);
    let x=side*(129+Math.cos(pt.angle)*dist)+pt.f*9-4.5;
    let y=Math.sin(pt.angle)*dist*.83-side*14;
    y+=win?-u*u*pt.lift*72:u*u*13;
    const a=power*(1-ss(u,pt.drift*.49+.24,1))*ss(t,0,.026);
    if(a<.01||Math.abs(y)>190)continue;
    const rr=pt.rad*(win?.91:1.15)*(1-.54*u);
    g.save();g.translate(x,y);g.rotate(side*pt.angle+(win?pt.tilt+u*5:0));
    if(win) {
      g.globalAlpha*=a*(.75+.24*Math.cos(15*u+pt.tilt));
      g.fillStyle=pt.f>.45?'#cf7f12':'#f8bd3e';
      g.fillRect(-rr,-rr*.64,rr*1.9,rr*(.5+Math.abs(Math.sin(pt.tilt+u*10))));
      if(pt.rad>3.8){g.fillStyle='#fff3b2';g.fillRect(-rr,-rr*.67,rr*1.94,.87)}
    }else{
      g.globalAlpha*=a;
      g.fillStyle=(id===0)===(pt.f<.71)?'#231912':'#a7250f';
      g.beginPath();g.ellipse(0,0,rr*(1.22+2.4*(1-norm(t,0,.16))),rr*.79,0,0,TAU);g.fill();
    }
    g.restore()
  }
}
function glint(g,x,y,r,t){
  if(t<=0||t>=1)return;
  g.save();g.translate(x,y);g.rotate(-.17);g.globalAlpha*=Math.sin(Math.PI*t);
  const k=r*(.43+.57*Math.sin(Math.PI*t)),grad=g.createRadialGradient(0,0,.1,0,0,k);
  grad.addColorStop(0,'#fffde9');grad.addColorStop(.2,'#ffe690e0');grad.addColorStop(1,'#ffab2800');
  g.fillStyle=grad;g.fillRect(-k,-k,k*2,k*2);
  g.fillStyle='#fffbe1';g.beginPath();g.moveTo(-k*1.28,0);g.quadraticCurveTo(-1,-1,0,-k*.76);g.quadraticCurveTo(1,-1,k*1.28,0);g.quadraticCurveTo(1,1,0,k*.76);g.quadraticCurveTo(-1,1,-k*1.28,0);g.fill();g.restore()
}
function flashMask(cache,s,frac) {
  const g=s.getContext('2d');g.clearRect(0,0,s.width,s.height);
  g.drawImage(cache.mask,0,0);g.globalCompositeOperation='source-in';
  const x=-420+frac*1350;
  const light=g.createLinearGradient(x,0,x+300,130);
  light.addColorStop(0,'#ffc34200');light.addColorStop(.29,'#fff3a9bd');light.addColorStop(.48,'#fffade');light.addColorStop(.53,'#fff5be');light.addColorStop(1,'#ffe37500');
  g.fillStyle=light;g.fillRect(0,0,s.width,s.height);g.globalCompositeOperation='source-over';
}
// Two weighted downstrokes. A dry red line breaks under the last note.
function lossMarks(ctx,t){
  const ink=accents.lose;
  const split=ss(t,1.074,1.35),run=easeOut(norm(t,.424,.744));
  if(run>0){
    ctx.save();ctx.translate(-7,136);ctx.rotate(-.009);
    ctx.beginPath();ctx.rect(-278,-45,585*run,108);ctx.clip();
    ctx.globalAlpha*=.93;
    ctx.drawImage(ink,0,0,540,184,-270,-50,270,92);
    const tether=1-ss(t,1.069,1.138);
    if(tether>0){
      ctx.save();ctx.strokeStyle='#872c1b';ctx.lineWidth=1.72*tether;
      ctx.beginPath();ctx.moveTo(-17,-5.2);ctx.quadraticCurveTo(-3,-4,14+split*6,-7.6+split*9);ctx.stroke();ctx.restore()
    }
    ctx.translate(6*split,9*split);ctx.rotate(.021*split);
    ctx.drawImage(ink,540,0,620,184,0,-50,310,92);ctx.restore()
  }
  for(let j=0;j<84;j++){
    const p=sparks[j],side=p.side;
    const after=j>=52;
    const dt=t-(after?1.057:side>0?.369:.087)-p.lag*1.8;
    if(dt<=0)continue;
    const u=norm(dt,0,after?.58:.78+p.f*.47);
    if(u>=1)continue;
    let x,y;
    if(after){
      x=(p.drift-.5)*211+side*(5+25*u);
      y=127+p.angle*8+u*u*70*p.lift;
    }else{
      const reach=easeOut(norm(dt,0,.23+p.f*.11));
      x=side*(185+(p.dist-45)*.70*reach+u*11);
      y=p.angle*106+(8-24*p.lift)*reach+u*u*83*p.drift;
    }
    if(y>184)continue;
    const size=p.rad*(after?.62:.92)*(1-u*.47);
    ctx.save();ctx.translate(x,y);ctx.rotate(p.tilt+.53*u);
    ctx.globalAlpha*=ss(dt,0,.046)*(1-ss(u,.30,1))*(1-ss(y,164,184));
    ctx.fillStyle=after||p.f<.22?'#842b24':p.f<.54?'#52616a':'#232830';
    ctx.beginPath();ctx.ellipse(0,0,size*.83,size*1.45,0,0,TAU);ctx.fill();ctx.restore()
  }
}
function lossLetters(ctx,t,tm,reduced){
  ctx.save();ctx.globalAlpha=1-ss(t,tm.fade,tm.clear);
  if(!reduced)lossMarks(ctx,t);
  for(let i=0;i<2;i++){
    const d=t-(i?tm.second:tm.first);
    const land=reduced?1:norm(d,-.08,.108),a=ss(land,0,.94);
    if(a<=0)continue;
    const side=i?1:-1,hit=Math.max(0,d);
    const sink=reduced?0:ss(t,1.066,1.366);
    const fall=reduced?0:ss(t,tm.fade+.038*i,tm.clear-.05+.05*i);
    const drift=reduced?0:Math.exp(-hit*10)*Math.sin(hit*15);
    const [ch,col]=info.lose[i];
    const x=side*(137+6*(1-land)+3*fall);
    const y=side*1-7-30*(1-land)**2+5*drift+sink*(i?10:3)+fall*17;
    const z=1+.108*(1-land)**2-.022*drift;
    ctx.save();ctx.translate(x,y);ctx.rotate(-.039+side*.018*(1-land)+sink*(i?.032:-.009));
    ctx.scale(z,z);ctx.globalAlpha*=a*(1-fall);
    ctx.drawImage(bake(ch,col).plate,-195,-180,390,360);
    ctx.restore()
  }
  ctx.restore()
}

function accent(win,loss){
  const mask=sheet(1160,184),g=mask.getContext('2d');
  g.setTransform(2,0,0,2,540,100);
  if(loss){
    stroke(g,[[-256,11,.3],[-218,5,4],[-144,-7,9],[-52,-9,6],[-17,-5,3],[-7,-6,.1]],rand(283),1.4);
    stroke(g,[[4,-8,.1],[32,-7,6],[91,-5,9],[169,1,5],[239,3,.2]],rand(961),1.45);
    return grained(mask,'red',31);
  }
  const v=win?[[-229,9,1],[-149,-1,6],[-63,-6,8],[33,-8,4],[161,-2,3],[256,-7,.2]]:
      [[-265,23,.1],[-198,10,6],[-129,-2,12],[-61,-4,7],[12,-7,5],[137,-12,3],[260,-24,.1]];
  stroke(g,v,rand(52),1.2);
  return grained(mask,win?'gold':'red',542);
}
let accents={};
function warmup(kind) {
  if(!info[kind])return;
  for(const [c,col] of info[kind])bake(c,col);
  if(!accents[kind])accents[kind]=accent(kind==='win',kind==='lose');
}
function create(canvas,opts={}) {
  const ctx=canvas.getContext('2d'), shine=sheet(780,720);
  canvas.style.pointerEvents='none';canvas.setAttribute('aria-hidden','true');
  let tick=0,last=null;
  function draw(kind,t){
    const tm=timing[kind], win=kind==='win';
    if(!tm)throw Error('Expected start, win or lose');
    ctx.setTransform(1,0,0,1,0,0);
    if(t<0||t>=tm.clear||!Number.isFinite(t)) {
      if(last!==null)ctx.clearRect(0,0,canvas.width,canvas.height);
      last=null;return
    }
    ctx.clearRect(0,0,canvas.width,canvas.height);last=kind;
    warmup(kind);
    const scale=Math.min(canvas.width/W,canvas.height/H);
    ctx.setTransform(scale,0,0,scale,canvas.width*.5,canvas.height*.5-6*scale);
    const reduced=!!opts.reduced;
    if(kind==='lose'){lossLetters(ctx,t,tm,reduced);return}
    const exit=ss(t,tm.fade,tm.clear);
    const early=reduced?1:ss(t,tm.first-.058,tm.first+.041);
    const leave=1-exit;
    ctx.save();ctx.globalAlpha=early*leave;
    if(!reduced){
      drops(ctx,0,t-tm.first,win);
      drops(ctx,1,t-tm.second,win);
      if(win) {drops(ctx,0,t-1.28,true,.47);drops(ctx,1,t-1.28,true,.47)}
      const u=norm(t,win?.47:.508,win?.81:.728);
      if(u>0) {
        ctx.save();
        ctx.translate(-5,144);ctx.rotate(win?-.025:-.024);
        ctx.beginPath();ctx.rect(-276,-58,586*easeOut(u),128);ctx.clip();
        ctx.globalAlpha*=win?.88:.91;
        ctx.drawImage(accents[kind],-270,-50,580,92);ctx.restore()
      }
    }
    for(let i=0;i<2;i++){
      const [ch,col]=info[kind][i],cache=bake(ch,col);
      const d=t-(i?tm.second:tm.first);
      const u=reduced?1:norm(d,-(win?.124:.056),win?.071:.012);
      if(u<=0)continue;
      const side=i?1:-1;
      const fall=ss(t,tm.fade+i*.056,tm.clear-.035+i*.035);
      const a=ss(u,0,1)*(1-fall);
      const hit=Math.max(0,d);
      const s=reduced?1:win?
        .806+.194*easeOut(u)+.047*Math.sin(hit*15)*Math.exp(-hit*8)+.018*hit:
        1+.415*(1-u)**2-.056*Math.sin(hit*30)*Math.exp(-hit*14)+.023*Math.max(0,1-hit*2);
      let x=side*(win?136:126),y=side*(win?-5:-8);
      if(!reduced){
        x+=side*((win?-22:32)*(1-u)+fall*9);
        y+=(win?42:-26)*(1-u)-fall*(win?17:8);
        if(!win&&i===0&&t>=tm.second)x-=4.5*Math.exp(-19*(t-tm.second));
      }
      ctx.save();ctx.translate(x,y);ctx.rotate((i?-.063:-.071)+(reduced?0:side*.113*(1-u)));
      ctx.scale(s,s);ctx.globalAlpha*=a;
      ctx.drawImage(cache.plate,-195,-180,390,360);
      if(win&&!reduced){
        const f=norm(t,.584+.21*i,.995+.21*i);
        if(f>0&&f<1){flashMask(cache,shine,f);ctx.drawImage(shine,-195,-180,390,360)}
      }
      ctx.restore()
    }
    if(win&&!reduced){
      glint(ctx,-63,-59,28,norm(t,.647,.997));
      glint(ctx,182,-98,24,norm(t,.876,1.246));
      glint(ctx,227,88,31,norm(t,1.203,1.596));
    }
    ctx.restore();
  }
  function stop(){
    cancelAnimationFrame(tick);tick=0;last=null;
    ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,canvas.width,canvas.height)
  }
  function play(kind){
    stop();warmup(kind);
    const start=performance.now();
    const frame=now=>{
      const t=(now-start)/1000;
      draw(kind,t);
      if(t<timing[kind].clear)tick=requestAnimationFrame(frame);else tick=0;
    };
    frame(start)
  }
  return {draw,play,stop,warmup};
}
root.SGSLetterFX=Object.freeze({create,timing,warmup});
})(window);




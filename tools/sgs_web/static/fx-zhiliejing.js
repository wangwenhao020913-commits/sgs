"use strict";
/*
 * 鸷烈境 · 轻量 Canvas 2D 动效
 * const fx = SgsZhiliejingFX.create()
 * fx.draw(ctx, {width,height}, {x,y,width,height}, 入境秒数)
 * 调度、清屏、设备像素比由调用方管理。无外部依赖。
 */
(function (root) {
  const {sin,cos,abs,max,min,sqrt,exp,floor,hypot,PI}=Math, TAU=PI*2;
  const clamp=x=>max(0,min(1,x));
  const S=(a,b,x)=>{const u=clamp((x-a)/(b-a));return u*u*(3-2*u)};
  const frac=x=>x-floor(x);
  const timing=Object.freeze({engulf:2, pull:2.75, cut:3, flash:3.075, shock:3.15, edge:5.15, ambient:7.25});
  // 单次青白屏闪，约两帧强光。随后短暂压暗，刀痕在原位亮起。
  function exposure(t){
    const dt=t-timing.flash;
    return dt<0 || dt>=.045 ? 0 : S(.045,.015,dt);
  }
  function random(seed) {
    return () => {
      seed^=seed<<13;seed^=seed>>>17;seed^=seed<<5;
      return (seed>>>0)/4294967296;
    };
  }
  // 预烘焙屏幕边缘、刀痕和墨浪。牌边烟雾只更新牌面附近的小画布。
  function texture(w,h,sample) {
    const c=document.createElement("canvas");
    c.width=w;c.height=h;
    const g=c.getContext("2d"), im=g.createImageData(w,h);
    for(let y=0,i=0;y<h;y++)for(let x=0;x<w;x++,i+=4)
      sample(im.data,i,(x+.5)/w,(y+.5)/h);
    g.putImageData(im,0,0);
    return c;
  }
  function bake(){
    let rand=random(245367);
    const table=Float32Array.from({length:16384},()=>rand()*2-1);
    function n(x,y,mask=127){
      const i=floor(x), j=floor(y);
      const a=i&mask, b=(i+1)&mask, c=(j&127)*128, d=((j+1)&127)*128;
      const u=x-i, v=y-j;
      return (1-v)*((1-u)*table[a+c]+u*table[b+c])
                +v*((1-u)*table[a+d]+u*table[b+d]);
    }
    function pigment(buf,i,f,a){
      const v=clamp(f), grain=rand()*5;
      buf[i]=10+201*v*v+grain;
      buf[i+1]=6+15*v*v*v+grain;
      buf[i+2]=11+14*v*v+grain;
      buf[i+3]=255*clamp(a);
    }
    // 可平铺的窄墨带。两层错速滚动，边缘与内侧的墨色自然分离。
    const edge=texture(512,64,(d,i,x,y)=>{
      const u=32*x, v=4.3*y;
      const a=n(u+.84*sin(x*TAU*5),v,31), b=n(u*2+1.72*a,v*1.6-1.45*a,63);
      const c=n(4*u+3.2*b,4*v+2.5*a);
      const w=.28+.25*a+.14*b+.078*c+.075*sin(x*TAU*5+1.4*a);
      const delta=w-y;
      const ink=S(-.18,.08,delta);
      const rim=1-S(.002,.05,abs(delta+.075*c));
      const opacity=max(.75*S(.22,0,y),.23*S(-.36,.06,delta)+ink*.70+rim*.22);
      pigment(d,i,.24+.23*b+.16*c+.19*a+.41*rim+.155*S(.04,.33,y),opacity*S(1,.68,y));
    });
    // 两个互相扰动的墨色场，可沿牌缘无缝流动。只有初始化时生成噪声。
    function inkFields(){
      const smoke=new Float32Array(512*256), dye=new Float32Array(smoke.length);
      function value(x,y,mx,my){
        const i=floor(x),j=floor(y);
        const x0=i&mx,x1=(i+1)&mx,y0=(j&my)<<7,y1=((j+1)&my)<<7;
        const fx=x-i,fy=y-j, u=fx*fx*(3-2*fx),v=fy*fy*(3-2*fy);
        const a=table[x0+y0]*(1-u)+table[x1+y0]*u;
        const b=table[x0+y1]*(1-u)+table[x1+y1]*u;
        return a+(b-a)*v;
      }
      for(let y=0,k=0;y<256;y++)for(let x=0;x<512;x++,k++){
        const u=x/32, v=y/32;
        const ax=value(u,v,15,7), ay=value(u+7.2,v+3.5,15,7);
        const b=value(u*2+ax*1.62,2*v+ay*1.75,31,15);
        const c=value(u*2+18.1+ay,2*v+7.6+1.4*ax,31,15);
        const tu=4*u+3*ax+1.35*c, tv=4*v+3*ay+1.85*b;
        const q=value(tu,tv,63,31);
        const z=value(2*tu+1.32*b,2*tv+1.73*q,127,63);
        smoke[k]=.54*ax+.27*b+.22*q+.095*z;
        dye[k]=.42*ay+.35*c+.26*b+.16*q+.08*z;
      }
      return {smoke,dye};
    }
    // 冲击波与刀痕的随机序列独立，调整牌边墨气不会改变斩击画面。
    rand=random(3815905213);
    function pressureWave(){
      const size=384;
      const image=texture(size,size,(d,i,x,y)=>{
        x=x*2-1;y=y*2-1;
        const r=sqrt(x*x+y*y);
        if(r>.995||r<.045)return;
        const a=Math.atan2(y,x), u=a*128/TAU;
        const m=n(4*x+2.8,4*y+3.6), b=n(11*x+2*m,11*y-2*m);
        const j=n(u,r*4+m*1.4), c=n(u*2+1.6*j,r*8+1.8*b);
        const flow=.41*m+.27*b+.22*j+.10*c;
        const h=.774-r+.059*flow+.036*sin(a*7)+.058*j;
        const crest=1-S(.0,.065,abs(h+.024*c));
        const density=S(-.06,.08,h)*S(.53,.17,h);
        const streak=S(.24,.78,j+.42*c)*S(.08,.52,r)*S(.91,.55,r);
        const alpha=clamp(.70*density+.74*streak+.43*crest+.21*S(-.17,.0,h));
        const f=.20+.28*b+.20*j+.16*c+.50*crest+.18*streak;
        pigment(d,i,f,alpha*S(.995,.84,r));
      });
      const g=image.getContext('2d');
      g.translate(size/2,size/2);g.scale(size/2,size/2);
      for(let k=0;k<95;k++){
        const a=rand()*TAU, r=.66+.26*rand(), len=.03+rand()*.23;
        g.globalAlpha=.19+rand()*.61;
        g.fillStyle=k%3?'#160b0f':'#ad1817';
        g.beginPath();
        g.moveTo(r*cos(a),r*sin(a));
        g.lineTo((r-len)*cos(a-.012),(r-len)*sin(a-.012));
        g.lineTo((r-len)*cos(a+.003),(r-len)*sin(a+.003));
        g.fill();
      }
      return image;
    }
    const fields=inkFields(),wave=pressureWave();
    // 两种强度共用同一根直轴，纹理正中心就是武将块中心。
    // 刀口最宽处在原点。飞白只沿刀轴分布，不改变中心线。
    function blade(open){
      const c=document.createElement('canvas');
      c.width=1280;c.height=160;
      const g=c.getContext('2d');
      g.translate(640,80);
      function stroke(length,radius,color,alpha){
        g.fillStyle=color;g.globalAlpha=alpha;g.beginPath();
        g.moveTo(-length,0);
        for(let i=-39;i<=40;i++){
          const u=i/40;
          const v=(1-Math.abs(u));
          g.lineTo(length*u,radius*v*(.48+.52*v));
        }
        for(let i=39;i>=-40;i--){
          const u=i/40;
          const v=(1-Math.abs(u));
          g.lineTo(length*u,-radius*v*(.48+.52*v));
        }
        g.fill();
      }
      if(!open){
        // 贴着刀锋的青白色晕光，手绘的细丝和刀芯一起收尖。
        for(let k=32;k>=1;k--)stroke(632,15+1.94*k,'#69e9f5',.029);
        stroke(637,24,'#71e7ed',.80);
        stroke(638,17,'#dcfcff',1);
        stroke(635,12,'#ffffff',1);
      }else{
        stroke(637,25,'#0b0b0e',.99);
        stroke(618,21,'#84131b',.98);
        stroke(598,16,'#16090d',1);
        stroke(525,9,'#020305',1);
      }
      for(let j=0;j<62;j++){
        const x=(rand()-.5)*1000;
        const len=(35+rand()**2*326)*(x>0?-1:1);
        const side=j%2===0?-1:1;
        const off=side*(21+rand()**2*40);
        const p=off*(1-abs(x)/650);
        g.fillStyle=open?(j%4?'#1f090c':'#c51e16'):(j%3?'#e7ffff':'#78ecf0');
        g.globalAlpha=.15+rand()*.64;g.beginPath();
        g.moveTo(x,p);
        g.lineTo(x+len,off*(1-abs(x+len)/650));
        g.lineTo(x,p+side*(.5+rand()**2*1.64));
        g.fill();
      }
      return c;
    }
    return {fields,wave,edge,cut:blade(false),rift:blade(true)};
  }
  let atlas;
  // 复用同一窄条，正常播放时不需要重采样噪声或读写逐帧像素。
  function strip(g,image,x,y,len,depth,angle,shift,alpha,repeat){
    if(alpha<.008||depth<.5||len<1)return;
    g.save();g.translate(x,y);g.rotate(angle);g.globalAlpha=clamp(alpha);
    const tile=len/repeat, pos=frac(shift);
    let first=tile*(1-pos);
    g.drawImage(image,512*pos,0,512*(1-pos),64,0,0,first,depth);
    for(let k=1;k<repeat;k++,first+=tile)g.drawImage(image,first,0,tile,depth);
    if(pos>0)g.drawImage(image,0,0,512*pos,64,first,0,tile*pos,depth);
    g.restore();
  }
  function border(g,img,w,h,t,strength,wind){
    const d=min(w,h)*(.106+.043*wind);
    for(let layer=0;layer<(wind>.01?2:1);layer++){
      const flow=layer?-.019*t+.39:.010*t;
      const depth=d*(layer ? .79:1.16)*(1+.103*sin(1.35*t+layer*2));
      const alpha=strength*(layer ? .68*wind:.99);
      strip(g,img,0,0,w,depth,0,flow,alpha,2);
      strip(g,img,w,h,w,depth,PI,flow+.53,alpha,2);
      strip(g,img,0,h,h,depth,-PI/2,flow+.12,alpha,1);
      strip(g,img,w,0,h,depth,PI/2,flow+.71,alpha,1);
    }
  }
  function card(g,img,bw,bh,t,amount,reach){
    const x=bw/2,y=bh/2, f=t*.043+reach*.39, depth=min(bw,bh)*(.148+.19*reach);
    const a=.89*amount;
    strip(g,img,x,-y,bw,depth,PI,f,a,1);
    strip(g,img,-x,y,bw,depth,0,f+.38,a,1);
    strip(g,img,-x,-y,bh,depth,PI/2,f+.19,a,1);
    strip(g,img,x,y,bh,depth,-PI/2,f+.60,a,1);
    g.globalAlpha=clamp(amount*(.43+.18*reach));g.strokeStyle='#a31c19';
    g.lineWidth=max(1,bw*.012);
    g.strokeRect(-x,-y,bw,bh);
    g.globalAlpha=1;
  }

  // 牌缘使用圆角矩形距离。把周向坐标与内外距离预存，整张牌共用一张小画布。
  function mistLayer(fields){
    const W=176,H=210,canvas=document.createElement('canvas');
    canvas.width=W;canvas.height=H;
    const ctx=canvas.getContext('2d'),image=ctx.createImageData(W,H);
    const dist=new Float32Array(W*H),u=new Int16Array(W*H),v=new Int16Array(W*H);
    for(let y=0,k=0;y<H;y++)for(let x=0;x<W;x++,k++){
      const X=(x+.5-W/2)*2.44/W, Y=(y+.5-H/2)*2.93/H;
      const dx=abs(X)-.36,dy=abs(Y)-.605;
      const d=min(max(dx,dy),0)+hypot(max(dx,0),max(dy,0))-.14;
      // 牌边的烟缕贴着矩形，远离牌面后沿弧线舒展开。
      const radius=hypot(X,Y);
      const curve=d+(.63*S(.015,.38,d)+.73*S(-.02,-.22,d))*(radius-.62-d);
      const sx=(x+.5)*208/W-.5, sy=(y+.5)*248/H-.5;
      const q=(Math.round(sy)&255)*512+Math.round(sx);
      const w=(Math.round(sy*3+6)&255)*512+(Math.round(sx*3+92)&511);
      const warp=.088*fields.smoke[q]+.031*fields.dye[w];
      const curl=.063*sin(7*X+2*Y+1.5*sin(7*Y))+.046*sin(11*Y-5*X+1.7*sin(X*8));
      dist[k]=curve+curl*.19+warp*.32;
      u[k]=Math.round(Math.atan2(Y,X)*512/TAU+140*curve+47*curl+4*sin(Y*13+6*X)+16*fields.dye[q]);
      v[k]=Math.round((curve+.55*curl+warp*.63+.024*cos(14*Y+3.1*sin(3*X)))*220);
    }
    return {canvas,ctx,image,dist,u,v,last:-1};
  }
  function mist(g,fields,layer,bw,bh,t){
    const {canvas,ctx,image,dist,u,v}=layer;
    const {smoke,dye}=fields;
    const time=min(t,2);
    const p=S(.18,2,time);
    // 凝滞时复用同一帧，收缩时让细缕继续向内卷。
    const pull=S(timing.pull,2.957,t), phase=time+.19*pull;
    if(phase!==layer.last){
      layer.last=phase;
      const route=76*phase+46*phase*phase;
      const aX=Math.round(route),aY=Math.round(-time*14+pull*28);
      const bX=Math.round(route*.63+203),bY=Math.round(61+time*39+pull*34);
      const width=.032+.355*p;
      const outer=1.8*width+.044, inner=1.13*width, radialShift=bX>>1, phase2=aX+(aX>>1);
      const close=.015+.095*p+.53*S(1.48,2,time);
      const data=image.data;
      for(let k=0,i=0;k<dist.length;k++,i+=4){
        const d=dist[k];
        if(d>outer || d< -close-.10){data[i+3]=0;continue}
        const a=((v[k]+aY)&255)*512+((u[k]+aX)&511);
        const b=((v[k]+bY)&255)*512+((u[k]+bX)&511);
        const c=(((v[k]*2+aY-radialShift)&255)<<9)+((u[k]*2+phase2)&511);
        const f=.63*smoke[a]+.51*dye[b]+.25*smoke[c];
        const h=.58*dye[a]+.44*smoke[b]+.32*dye[c];
        const delta=width*(.78+1.16*f+.42*h)-d;
        const body=S(-.04,.085,delta);
        const veil=S(-.22,.098,delta);
        const opacity=(.55*veil+.45*body)*S(-close-.046,-close+.073,d+.099*f)
          *S(outer,inner,d);
        const line=1-S(.002,.029,abs(delta+.034*h));
        const vein=1-S(.005,.118,abs(h-.28*f+.62*d-.29));
        const black=S(-.52,-.06,d);
        const hue=clamp((.42+.66*h-.21*f+.224*line+.253*vein+.135*smoke[c]+.095*smoke[b])*black);
        data[i]=12+198*hue*hue;
        data[i+1]=6+17*hue*hue*hue;
        data[i+2]=13+14*hue*hue;
        data[i+3]=255*opacity;
      }
      ctx.putImageData(image,0,0);
    }
    const w=2.44*bw*(1+.082*p+.083*pull),h=2.93*bh/1.49;
    g.globalAlpha=S(.04,.51,time);
    g.drawImage(canvas,-w/2,-h/2,w,h);
    g.globalAlpha=1;
  }
  function gather(g,img,layer,bw,bh,t){
    const time=min(t,2), p=time/2, u=S(timing.pull,2.957,t);
    const stop=t<2 ? 0 : S(2.105,2,t);
    const s=(1-.986*u)*(1+.088*stop);
    const power=S(0,.49,time);
    g.save();g.scale(s,s);
    card(g,img.edge,bw,bh,time*2.8,power,p);
    // 四边墨色从外沿向牌面内部渗透，最后的墨心在 2 秒整合拢。
    const close=S(1.48,2,time), iw=(1-close)*bw, ih=(1-close)*bh;
    if(close>0){
      g.fillStyle='#110b0f';g.globalAlpha=power;
      g.beginPath();g.rect(-bw/2,-bh/2,bw,bh);g.rect(-iw/2,-ih/2,iw,ih);
      g.fill('evenodd');
    }
    if(time>.04&&u<.994)mist(g,img.fields,layer,bw,bh,t);
    g.restore();
  }
  // 从牌心向两端同时延展。宽度变化时保持 y=0，刀痕不平移。
  function cutter(g,img,age,w,h,cx,cy,bh,light,recoil){
    const side=(cx-w*.5)*(cy-h*.5);
    const angle=(side>.002*w*h?1:-1)*min(.895,Math.atan2(.96*h,w));
    const ca=cos(angle),sa=abs(sin(angle));
    const left=min(cx/ca,(angle<0?h-cy:cy)/sa);
    const right=min((w-cx)/ca,(angle<0?cy:h-cy)/sa);
    const kick=S(-.07,0,age);
    const extend=1-(1-clamp(age/.094))**2;
    // 近侧和远侧分别伸到屏幕边缘，两个尖端都能收细。
    const seed=bh*(.025+.195*kick);
    const L=max(.2,seed+(1.003*left-seed)*extend);
    const R=max(.2,seed+(1.003*right-seed)*extend);
    function stamp(image,depth){
      if(depth<.1)return;
      if(abs(L-R)<.01){
        g.drawImage(image,-L,-depth/2,L+R,depth);
      }else{
        g.drawImage(image,0,0,640,160,-L,-depth/2,L+.25,depth);
        g.drawImage(image,640,0,640,160,-.25,-depth/2,R+.25,depth);
      }
    }
    const thick=min(.36*bh,.105*min(w,h));
    const fade=S(.48,.22,age);
    const bladeHeight=thick*(1+.32*recoil)*(.12+.16*kick+1.86*S(0,.068,age))*(1-.934*S(.098,.316,age));
    g.save();
    g.rotate(angle);
    // 亮场中保留墨色切口与一线白锋，避免刀痕被白光吞没。
    if(light>.20){
      g.globalAlpha=1;
      stamp(img.rift,thick*(2.16+.75*light));
      g.fillStyle='#f9ffff';
      g.beginPath();
      g.moveTo(-L,0);g.lineTo(0,-thick*.089);
      g.lineTo(R,0);g.lineTo(0,thick*.089);g.fill();
      g.restore();
      return;
    }
    // 先亮出直锋，再让同一位置的暗色裂口张开，墨浪从中涌出。
    if(age>.074){
      const open=S(.074,.217,age), gap=thick*open*1.97;
      g.globalAlpha=fade*open;
      stamp(img.rift,gap);
    }
    if(age<.38){
      g.globalAlpha=(.38+.62*kick)*S(.375,.185,age);
      if(age>=0&&age<.03){
        g.fillStyle='#f6fcff';g.beginPath();
        g.moveTo(-L,0);g.lineTo(0,-thick*.066);
        g.lineTo(R,0);g.lineTo(0,thick*.066);g.fill();
      }else{
        stamp(img.cut,bladeHeight);
      }
    }
    g.restore();
  }
  // 飞雪在 t=2 的位置由种子唯一确定。每一片只在波锋抵达时变色。
  function flakes(rand,count){
    return Array.from({length:count},(_,i)=>{
      const a=rand()*TAU,r=.105+rand()**1.38*.906,z=rand()**2;
      return {a,r,z,spin:TAU*rand(),size:1.34+z*4.06+(i%19===0?3.6:0),
        pull:.44+.64*rand(), curve:1.24+.82*rand(), rate:1.7+rand()*2.7,
        length:.045+.65*rand()**2.4, tumble:rand()*6.2-3.1,
        alpha:.65+.34*rand(),air:.052+.096*rand(),red:i%3?0:1};
    });
  }
  function flake(g,x,y,size,dx,dy,spin,alpha){
    const s=sin(spin)*size, c=cos(spin)*size;
    g.globalAlpha=clamp(alpha);
    g.beginPath();
    g.moveTo(x+c,y+s);
    g.lineTo(x-s*.69,y+c*.60);
    g.lineTo(x-c-dx,y-s-dy);
    g.lineTo(x+s*.54,y-c*.84);
    g.fill();
  }
  function snow(g,pool,t,cx,cy,w,h,far,unit,light){
    const age=t-timing.shock, pull=min(t,2);
    const drift=1.2-.16*pull-.22*pull*pull+.16*(2-pull)*S(1.48,1.82,pull);
    const negative=t>=timing.cut&&t<timing.cut+.031;
    let shade=-1;
    for(const p of pool){
      const elapsed=age-p.r*.59;
      const live=elapsed>=0;
      const tint=live?1+p.red:0;
      let r=p.r,a=p.a,alpha=p.alpha,size=p.size*unit, spin=p.spin, x,y,dx=0,dy=0;
      if(t<2){
        r=.07+frac(p.r-.07+p.pull*drift);
        a+=p.curve*Math.log((p.r+.08)/(r+.08));
        alpha*=S(.025,.48+.26*p.z,t)*S(.095,.204,r)*S(1.07,.94,r);
        const l=far*(.006+p.z*.016)*(.21+.84*pull)*p.pull*(1+.54*S(1.7,2,t));
        spin=a+2.13;
        dx=l*cos(spin);dy=l*sin(spin);
      }else if(!live){
        // 在波锋到达前，所有雪片的位置和朝向始终保持不变。
        size*=1.36;
        alpha*=1.18*S(.095,.204,r)*S(1.07,.94,r);
      }
      x=cx+far*r*cos(a);y=cy+far*r*sin(a);
      if(live){
        const e=1-exp(-elapsed*p.rate), wind=elapsed-e/p.rate;
        const ang=a+.145*p.tumble, l=far*p.length*e;
        x+=l*cos(ang)+h*.042*wind*sin(p.spin+elapsed*1.42);
        y+=l*sin(ang)+h*p.air*wind;
        const blur=far*.023*(.07+p.length)*p.rate*(1-e);
        dx=blur*cos(ang);dy=blur*sin(ang);
        spin=ang+p.tumble*wind;
        alpha*=S(4.06,2.17,age+.58*p.z);
        size*=1.28+.27*S(1.58,.52,age);
      }
      if(alpha<=.01||x< -32||y< -32||x>w+32||y>h+32)continue;
      if(tint!==shade){
        shade=tint;
        g.fillStyle=shade===0?(light>.52?'#24272a':negative?'#d9e3e4':'#f8fcff'):shade===1?'#f32f23':'#b91017';
      }
      flake(g,x,y,size,dx,dy,spin,alpha);
    }
    g.globalAlpha=1;
  }
  function falling(g,dust,t,w,h,unit,power){
    g.fillStyle='#ac1818';
    for(const p of dust){
      const q=frac(t*(.086+.07*p.z)+p.r);
      const a=p.spin+q*TAU;
      const x=w*frac(p.a/TAU+.023*sin(2*a)-.028*q),y=(1.05*q-.025)*h;
      flake(g,x,y,p.size*unit,0,0,a*1.68,.84*power*p.alpha*S(0,.08,q)*S(1,.9,q));
    }
    g.globalAlpha=1;
  }
  function create(options={}){
    const rng=random((options.seed??15359)||1);
    const flash=clamp(options.flash??1);
    const density=min(1.5,max(0,options.density??1));
    const pool=flakes(rng,Math.round(360*density)),dust=flakes(rng,Math.round(18*density));
    const img=atlas||(atlas=bake());
    const layer=mistLayer(img.fields);
    function draw(ctx,view,block,t){
      if(!block||!(t>=0&&Number.isFinite(t)))return;
      const w=view.width,h=view.height,bw=block.width,bh=block.height;
      if(!(w>0&&h>0&&bw>0&&bh>0))return;
      const cx=block.x+bw/2,cy=block.y+bh/2;
      const far=hypot(max(cx,w-cx),max(cy,h-cy));
      const unit=max(.52,min(w/1440,h/810));
      const b=t-timing.shock,c=t-timing.cut;
      const negative=c>=0&&c<.031;
      const ending=S(1.56,2.56,b);
      const idle=S(1.36,2.5,b);
      ctx.save();
      ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;
      if(t<timing.ambient){
        // 震感由爆发的墨浪和暗场承担，飞雪与刀痕保持锚定。
        const light=flash*exposure(t);
        const recoil=flash*S(.102,.120,c)*S(.208,.13,c);
        const shake=b>=0&&b<.40?h*.009*exp(-10*b):0;
        const arrest=t<2 ? 0 : .22+.174*S(2.105,2,t);
        const fog=.59*S(0,1.92,t)+arrest+.105*S(timing.pull,2.962,t)-.25*S(.095,1.79,b);
        ctx.fillStyle=negative?'#050507':(t>=2&&b<0?'#080910':'#110d13');
        ctx.globalAlpha=negative ? .985:clamp((fog+.082*recoil)*(1-ending));
        if(ctx.globalAlpha>.003)ctx.fillRect(-.014*w,-.014*h,w*1.028,h*1.028);
        if(light>0){
          ctx.fillStyle='#e6fcff';
          ctx.globalAlpha=.956*light;
          ctx.fillRect(0,0,w,h);
        }
        ctx.globalAlpha=1;
        ctx.save();ctx.translate(cx,cy);
        if(t<timing.cut)gather(ctx,img,layer,bw,bh,t);
        if(b>0&&b<2){
          const d=far*2*(b/.59)/.774;
          ctx.save();ctx.translate(shake*sin(128*b),shake*cos(106*b));
          ctx.globalAlpha=S(0,.048,b)*S(1.11,.52,b);
          if(ctx.globalAlpha>.003)ctx.drawImage(img.wave,-d/2,-d/2,d,d);
          ctx.restore();
        }
        if(c>=-.07&&c<.48)cutter(ctx,img,c,w,h,cx,cy,bh,light,recoil);
        ctx.restore();
        if(t>.026)snow(ctx,pool,t,cx,cy,w,h,far,unit,light);
      }
      if(b>.25){
        const wind=S(.25,.75,b)*S(2,.76,b);
        border(ctx,img.edge,w,h,t+.37*min(b,2),max(idle*.92,wind),wind);
      }
      if(idle>0){
        ctx.save();ctx.translate(cx,cy);
        card(ctx,img.edge,bw,bh,t,idle*(.76+.16*sin(t*1.9)),.085);
        ctx.restore();
        falling(ctx,dust,t,w,h,unit,idle);
      }
      ctx.restore();
    }
    return {draw,timing};
  }
  root.SgsZhiliejingFX=Object.freeze({create});
})(window);

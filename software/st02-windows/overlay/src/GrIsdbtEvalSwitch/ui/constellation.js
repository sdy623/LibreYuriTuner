(function (root) {
  'use strict';
  const RANGE = 1.4;
  const LEVELS = [-7,-5,-3,-1,1,3,5,7].map(value=>value/Math.sqrt(42));
  function geometry(width, height) {
    const left=52, right=18, top=18, bottom=48;
    const size=Math.max(1,Math.min(width-left-right,height-top-bottom));
    const x=left+(width-left-right-size)/2, y=top+(height-top-bottom-size)/2;
    return {x,y,size,scale:size/(RANGE*2),px(value){return x+size/2+value*this.scale;},py(value){return y+size/2-value*this.scale;}};
  }
  function inspect(input) {
    const points=[]; let invalid=0, outside=0;
    for(const pair of Array.isArray(input)?input:[]) {
      if(!Array.isArray(pair)||pair.length<2||!Number.isFinite(pair[0])||!Number.isFinite(pair[1])){invalid++;continue;}
      if(Math.abs(pair[0])>RANGE||Math.abs(pair[1])>RANGE){outside++;continue;}
      points.push([pair[0],pair[1]]);
    }
    return {points,invalid,outside,total:Array.isArray(input)?input.length:0};
  }
  class Plot {
    constructor(canvas) {
      this.canvas=canvas; this.mode='density'; this.reference=true; this.modulation='64QAM'; this.frame=inspect([]); this.dim=false;
      this.observer=new ResizeObserver(()=>this.draw()); this.observer.observe(canvas);
      this.onResize=()=>this.draw(); root.addEventListener('resize',this.onResize);
      document.fonts.ready.then(()=>this.draw());
    }
    update(points, options={}) { this.frame=inspect(points); Object.assign(this,options); this.draw(); return this.frame; }
    draw() {
      const rect=this.canvas.getBoundingClientRect(); if(rect.width<1||rect.height<1)return;
      const ratio=Math.max(1,root.devicePixelRatio||1), width=rect.width,height=rect.height;
      const backingWidth=Math.round(width*ratio),backingHeight=Math.round(height*ratio);
      if(this.canvas.width!==backingWidth||this.canvas.height!==backingHeight){this.canvas.width=backingWidth;this.canvas.height=backingHeight;}
      const ctx=this.canvas.getContext('2d'); ctx.setTransform(backingWidth/width,0,0,backingHeight/height,0,0); ctx.clearRect(0,0,width,height);
      const g=geometry(width,height); this.lastGeometry={...g,width,height,ratio};
      this.canvas.dataset.plotSize=g.size.toFixed(3);this.canvas.dataset.axisScale=g.scale.toFixed(5);this.canvas.dataset.renderMode=this.mode;
      this.canvas.dataset.sampleCount=String(this.frame.points.length);this.canvas.dataset.invalidCount=String(this.frame.invalid);this.canvas.dataset.outsideCount=String(this.frame.outside);
      ctx.fillStyle='#04090f';ctx.fillRect(g.x,g.y,g.size,g.size);ctx.lineWidth=1;
      for(let n=-5;n<=5;n++) {
        const value=n*.25;ctx.strokeStyle=n===0?'#36465a':n%2===0?'#1c2a39':'#111d2a';ctx.beginPath();ctx.moveTo(g.px(value),g.y);ctx.lineTo(g.px(value),g.y+g.size);ctx.moveTo(g.x,g.py(value));ctx.lineTo(g.x+g.size,g.py(value));ctx.stroke();
      }
      ctx.strokeStyle='#354354';ctx.strokeRect(g.x,g.y,g.size,g.size);
      ctx.fillStyle='#93a2b4';ctx.font='10px "IBM Plex Mono", Consolas, monospace';
      for(const tick of [-1,-.5,0,.5,1]) {
        ctx.textAlign='center';ctx.fillText(tick.toFixed(1),g.px(tick),g.y+g.size+17);
        ctx.textAlign='right';ctx.fillText(tick.toFixed(1),g.x-9,g.py(tick)+3);
      }
      ctx.font='10px '+getComputedStyle(this.canvas).fontFamily;ctx.textAlign='center';ctx.fillText(root.ReceiverI18n?.t('inPhase')||'IN-PHASE (I)',g.x+g.size/2,g.y+g.size+37);
      ctx.save();ctx.translate(13,g.y+g.size/2);ctx.rotate(-Math.PI/2);ctx.fillText(root.ReceiverI18n?.t('quadrature')||'QUADRATURE (Q)',0,0);ctx.restore();
      ctx.save();ctx.beginPath();ctx.rect(g.x,g.y,g.size,g.size);ctx.clip();
      if(this.reference&&this.modulation==='64QAM') {
        ctx.strokeStyle='#637183';ctx.lineWidth=.8;ctx.beginPath();
        for(const i of LEVELS)for(const q of LEVELS){const x=g.px(i),y=g.py(q);ctx.moveTo(x-3,y);ctx.lineTo(x+3,y);ctx.moveTo(x,y-3);ctx.lineTo(x,y+3);}ctx.stroke();
      } else if(this.reference&&this.modulation==='TC8PSK') {
        ctx.strokeStyle='#637183';ctx.lineWidth=.8;ctx.beginPath();
        for(let k=0;k<8;k++){
          const a=k*Math.PI/4,x=g.px(Math.cos(a)),y=g.py(Math.sin(a));
          ctx.moveTo(x+4,y);ctx.arc(x,y,4,0,2*Math.PI);
        }
        ctx.stroke();
      }
      if(this.mode==='density') {
        const cell=2.2,bins=new Map();let peak=1;
        for(const [i,q] of this.frame.points){const x=Math.floor((g.px(i)-g.x)/cell),y=Math.floor((g.py(q)-g.y)/cell),key=x+','+y;const bin=bins.get(key)||{x,y,n:0};bin.n++;bins.set(key,bin);peak=Math.max(peak,bin.n);}
        for(const bin of bins.values()) {
          const strength=Math.log1p(bin.n)/Math.log1p(peak),alpha=(.46+.54*strength)*(this.dim ? .35 : 1);
          ctx.fillStyle='rgba('+Math.round(30+90*strength)+','+Math.round(171+54*strength)+','+Math.round(221+28*strength)+','+alpha+')';
          ctx.fillRect(g.x+bin.x*cell,g.y+bin.y*cell,cell,cell);
        }
      } else {
        ctx.fillStyle=this.dim?'rgba(71,177,213,.28)':'rgba(55,194,238,.78)';
        for(const [i,q] of this.frame.points){ctx.beginPath();ctx.arc(g.px(i),g.py(q),1.2,0,Math.PI*2);ctx.fill();}
      }
      ctx.restore();
    }
    destroy(){this.observer.disconnect();root.removeEventListener('resize',this.onResize);}
  }
  const api={RANGE,LEVELS,geometry,inspect,Plot};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.ReceiverConstellation=api;
})(typeof window==='undefined'?{}:window);

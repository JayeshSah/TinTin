(function(env) {
  const {homeCanvas,roamCanvas,layerCanvas}=env;
  const callbacks=[], rafs=[];
  let clockNow=0, randomState=0x5eeda123;
  const performance={now:()=>clockNow};
  const math=Object.create(Math);
  math.random=()=>{ randomState=(Math.imul(randomState,1664525)+1013904223)>>>0;return randomState/4294967296; };
  const rgba=s=>typeof s==='string' && /^#[0-9a-f]{8}$/i.test(s)
    ? 'rgba('+parseInt(s.substr(1,2),16)+','+parseInt(s.substr(3,2),16)+','+parseInt(s.substr(5,2),16)+','+(parseInt(s.substr(7,2),16)/255)+')' : s;
  const unit=[1,0,0,1,0,0];
  const mult=(a,b)=>[a[0]*b[0]+a[2]*b[1],a[1]*b[0]+a[3]*b[1],a[0]*b[2]+a[2]*b[3],a[1]*b[2]+a[3]*b[3],a[0]*b[4]+a[2]*b[5]+a[4],a[1]*b[4]+a[3]*b[5]+a[5]];
  const ctx=target=>{
    const q=target.getContext('2d'), stack=[];
    let m=unit, w={width:0,height:0};
    const g={canvas:w};
    const set=(a,b,c,d,e,f)=>q.setTransform(a,b,c,d,e,f);
    const apply=()=>set(m[0],m[1],m[2],m[3],m[4],m[5]);
    const method=key=>g[key]=q[key].bind(q);
    for(const k of ['beginPath','closePath','moveTo','lineTo','quadraticCurveTo','bezierCurveTo','arc','arcTo','stroke','fill','fillRect','clearRect','fillText','rect'])method(k);
    // Qt applies Context2D's winding rule on fill(), not when it copies a
    // fresh path for clip(). A transparent source-over fill sets the rule
    // without modifying the pixels; then overlapping body circles clip as one.
    g.clip=rule=>{const fill=q.fillStyle,old=q.fillRule;if(rule==='evenodd')q.fillRule=Qt.OddEvenFill;q.fillStyle=Qt.rgba(0,0,0,0);q.fill();q.fillStyle=fill;q.clip();if(rule==='evenodd')q.fillRule=old;};
    g.save=()=>{stack.push(m);q.save();};
    g.restore=()=>{m=stack.pop();q.restore();};
    g.setTransform=(...args)=>{m=args.length===1 ? args[0].slice() : args;apply();};
    g.getTransform=()=>m.slice();
    g.transform=(...a)=>{m=mult(m,a);apply();};
    g.translate=(x,y)=>g.transform(1,0,0,1,x,y);
    g.scale=(x,y)=>g.transform(x,0,0,y,0,0);
    g.rotate=a=>g.transform(Math.cos(a),Math.sin(a),-Math.sin(a),Math.cos(a),0,0);
    g.ellipse=(x,y,rx,ry,r,start,end)=>{
      if(start!==0 || Math.abs(end-2*Math.PI)>1e-8) throw Error('Unsupported ellipse arc');
      if(!r) { q.ellipse(x-rx,y-ry,2*rx,2*ry);return; }
      // Original uses whole ellipses; rotate their geometric ellipse instead of affecting later path operations.
      const k=.5522847498307936, c=Math.cos(r), s=Math.sin(r);
      const p=(a,b)=>[x+a*c-b*s,y+a*s+b*c];
      q.moveTo(...p(rx,0));
      q.bezierCurveTo(...p(rx,k*ry),...p(k*rx,ry),...p(0,ry));
      q.bezierCurveTo(...p(-k*rx,ry),...p(-rx,k*ry),...p(-rx,0));
      q.bezierCurveTo(...p(-rx,-k*ry),...p(-k*rx,-ry),...p(0,-ry));
      q.bezierCurveTo(...p(k*rx,-ry),...p(rx,-k*ry),...p(rx,0));q.closePath();
    };
    for(const k of ['fillStyle','strokeStyle','lineCap','lineJoin','lineWidth','globalAlpha','font','textAlign'])
      Object.defineProperty(g,k,{get:()=>q[k],set:v=>q[k]=v&&v.gradient?v.gradient:rgba(v)});
    for(const k of ['createLinearGradient','createRadialGradient'])
      g[k]=(...a)=>{const gr=q[k](...a);return {gradient:gr,addColorStop:(i,c)=>gr.addColorStop(i,rgba(c))};};
    g.drawImage=(src,x,y)=>{if(src!==layer.wrapped.canvas)throw Error('Unknown image source');q.drawImage(layerCanvas,x,y);};
    return g;
  };
  function element(){return {textContent:'',disabled:false,dataset:{},style:{},classList:{toggle(){}},addEventListener(){},setAttribute(){},append(){}};}
  const els={};
  const elem=id=>els[id]||(els[id]=element());
  const tile=elem('tile'), panel=elem('panel'), cat=elem('cat'), roamEl=elem('roam');
  const box=(x,y,w,h)=>({left:x,top:y,right:x+w,bottom:y+h,width:w,height:h});
  tile.style.left='420px';tile.style.top='190px';
  tile.getBoundingClientRect=()=>box(parseFloat(tile.style.left),parseFloat(tile.style.top),300,130);
  let panelBox=null;
  panel.getBoundingClientRect=()=>{const t=tile.getBoundingClientRect();return panelBox||box(t.left+122,t.top+12,178,102);};
  const tileDraw=ctx(homeCanvas), roamDraw=ctx(roamCanvas);
  const layer={wrapped:ctx(layerCanvas)};
  cat.getContext=()=>tileDraw;
  roamEl.getContext=()=>roamDraw;
  const document={
    body:element(),documentElement:element(),getElementById:elem,querySelectorAll:()=>[],querySelector:()=>null,
    addEventListener(){},dispatchEvent:()=>true,createElement:n=>n==='canvas'?{getContext:()=>layer.wrapped}:element()
  };
  const window={}, location={search:'?desktop=1'}, URLSearchParams=function(){this.has=k=>k==='desktop';};
  const matchMedia=()=>({matches:false,addEventListener(){}}), addEventListener=()=>{};
  const requestAnimationFrame=cb=>{rafs.push(cb);return 1;};
  const setTimeout=(cb,ms)=>{callbacks.push([clockNow+ms,cb]);return 1;};
  const setInterval=()=>{};
  let devicePixelRatio=1.5,innerWidth=env.worldW,innerHeight=env.worldH;
  const proxy={Math:math, document,window,location,URLSearchParams,matchMedia,addEventListener,requestAnimationFrame,setTimeout,setInterval,performance};
  return {proxy,get scale(){return devicePixelRatio;}, set scale(v){devicePixelRatio=v;},
    advance(t){clockNow=t;const jobs=callbacks.splice(0);for(const j of jobs)if(j[0]<=t)j[1]();else callbacks.push(j);for(const cb of rafs.splice(0))cb(t);},
    due(t){return rafs.length>0 || callbacks.some(j=>j[0]<=t);},
    setPanel:value=>{panelBox=value;},tile,panel,cat,roamEl,els,world(){return [innerWidth,innerHeight];}
  };
})

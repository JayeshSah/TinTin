return function(env) {
  const sh=makeShim(env);
  const {Math,document,window,location,URLSearchParams,matchMedia,addEventListener,requestAnimationFrame,setTimeout,setInterval,performance}=sh.proxy;
  let [innerWidth,innerHeight]=sh.world(),displayRevision=0;
  let devicePixelRatio=1.5, appearanceRevision=0;
  const appearanceCatalogue=()=>COATS.map(row=>({coat:row[0],color:row[1],type:row[9]}));
  const entriesObject=rows=>rows.reduce((o,row)=>{o[row[0]]=row[1];return o;},{});
  let observedHuntReach=0,visualWakeUntil=-1e9,wakeCycle=null;
  const reachLimit=/* REACH_LIMIT */,rollEnabled=/* ROLL_ENABLED */;
  let bellyRoll=null,petLast=-1e9,petHeld=0;
  /* ORIGINAL */
  /* ASTRA_ROLL */
  function rollEdge(){return {pose:Object.assign({},S),angles:tail.map(v=>v.a)}}
  function rollTime(r){return r.elapsed}
  function startBellyRoll(fromPet=false){
    if(!rollEnabled||bellyRoll)return false;
    forced=null;washT=-1e9;hunt.until=-1e9;bf=null;
    bellyRoll={t:clock,total:3000,fromPet,entry:rollEdge(),face:S.face<0?-1:1,
      elapsed:0,contact:fromPet?now():-1e9,enjoy:0,rubAt:-1e9,mood:0};
    return true;
  }
  function noteBellyPet(ms,d,on){
    if(!rollEnabled||!on||d<1)return;
    const gap=ms-petLast;
    if(bellyRoll){bellyRoll.contact=ms;bellyRoll.rubAt=clock;return;}
    if((dir.node!=='sit'&&dir.node!=='sleep')||(trip.mode!=='home'&&trip.mode!=='rest')||trip.urgent||joy||call.activity==='error'||call.activity==='working'){petHeld=0;return;}
    petHeld=gap>650?0:petHeld+Math.min(gap,240);petLast=ms;
    if(petHeld>=1500){petHeld=0;startBellyRoll(true);}
  }
  function advanceBelly(d){
    if(!bellyRoll)return;
    const r=bellyRoll,stroking=now()-r.contact<240;
    if(stroking&&r.elapsed<=1400)r.elapsed=Math.min(1400,r.elapsed+d);
    else r.elapsed+=d;
    r.mood=clamp(r.mood+(stroking&&r.elapsed<=1400?1:-1)*d/280,0,1);
    r.enjoy=ease(r.mood)*ease((r.elapsed-970)/400);
    if(r.elapsed>=r.total){bellyRoll=null;ptr.stroke=-1e9;petHeld=0;plan();}
  }
  function drawBellyRoll(){
    const elapsed=rollTime(bellyRoll);doing='bellyroll';
    astraRoll(g,bellyRoll,elapsed,elapsed>2550?rollEdge():bellyRoll.entry);
    marks(MID);
  }
  const catalog=appearanceCatalogue();
  let huntCases=null;
  function capHuntPaw(ax,ay,fx,fy){
    const dx=fx-ax,dy=fy-ay,f=Math.min(1,reachLimit/(Math.hypot(dx,dy)||1));
    return [ax+dx*f,ay+dy*f];
  }
  function parkAway(){
    trip.mode='rest';trip.leg={rest:1e9};trip.legs=[];trip.from=at();trip.t=clock;
    trip.urgent=false;trip.homing=false;trip.parked=true;trip.parkAfterJump=false;trip.manual=false;
  }
  function wakeOnce(){
    visualWakeUntil=clock+8000;
    // Explicitly waking an already parked cat does not override its owner's
    // prior drag. An active call owns the pose, not this one-shot ritual.
    if(call.phase!=='live'&&!call.mic&&trip.mode==='home'){
      wakeCycle={stage:'stretch',started:clock};
      visualWakeUntil=clock+15000;
      dir.nap=true;
    }
    plan();
  }
  function cancelWake(keepAwake=false){
    if(!wakeCycle)return;
    wakeCycle=null;
    if(trip.mode!=='home')parkAway();
    visualWakeUntil=keepAwake?clock+4000:-1e9;
  }
  function advanceWake(){
    if(!wakeCycle)return;
    if(call.phase==='live'||call.mic){cancelWake();plan();return;}
    if(wakeCycle.stage==='stretch'&&dir.node==='sit'&&clock-dir.t>250){
      const p=at(),b=home.box,screen=floorAt(p.x);
      const side=p.x<b.left+b.width/2?-1:1,margin=Math.ceil(62*devicePixelRatio);
      const x=screen?clamp(p.x+side*100,screen.left+margin,screen.right-margin):p.x;
      // Do not walk over the controls or invent a return teleport.
      if((x-p.x)*side>28&&Math.abs(p.y-floorY(p.x))<3){
        trip.legs=[{walk:x},{rest:650},{walk:home.x+MID}];
        trip.urgent=false;trip.homing=true;trip.parked=false;
        wakeCycle.stage='walk';next();
      }else{wakeCycle.stage='settle';wakeCycle.until=clock+650;}
    }else if(wakeCycle.stage==='walk'&&trip.mode==='home'){
      wakeCycle.stage='settle';wakeCycle.until=clock+650;
    }else if(wakeCycle.stage==='settle'&&clock>=wakeCycle.until){
      wakeCycle=null;visualWakeUntil=-1e9;plan();
    }
  }
  function strollHere(manual=false,box=home.box){
    if(manual)parkAway();
    else {
      if(trip.mode==='home')return stroll();
      if(trip.mode!=='rest'||!trip.parked||!playful())return false;
    }
    const p=at(),side=manual?(p.x<box.left+box.width/2?-1:1):(innerWidth-p.x>330?1:-1);
    const margin=Math.ceil(62*devicePixelRatio),fy=floorY(p.x);
    // Use the real scaled body margin, and retreat from the current controls.
    let x=clamp(p.x+side*220,margin,innerWidth-margin);
    if(manual && Math.abs(x-p.x)<30 && box.bottom<=fy-GROUND*devicePixelRatio-4)
      x=clamp(p.x-side*220,margin,innerWidth-margin);
    trip.legs=[];
    if(Math.abs(p.y-fy)>.5)trip.legs.push({jump:{x:p.x,y:fy}});
    trip.legs.push(...cross(p.x,x));
    trip.urgent=manual;trip.manual=manual;
    next();return true;
  }
  const moveTile=(c,keepDocked=false)=>{
    if(trip.mode==="home"&&!keepDocked&&!c.initial)parkAway();
    sh.setPanel(c.panel);sh.tile.style.left=c.x+'px';sh.tile.style.top=c.y+'px';measure();
    if(trip.homing){trip.homing=false;headHome(trip.urgent);}
  };
  const cmd=c=>{
    const a=window.kittenCall;
    if(['drag','manual-stroll','recall','idle','end'].includes(c.action)){
      bellyRoll=null;petHeld=0;cancelWake(c.action==='drag');
    }
    switch(c.action){
      case 'world': a.desktop({floors:c.floors,perches:[]}); break;
      case 'display':
        wakeCycle=null;visualWakeUntil=-1e9;bellyRoll=null;hunt.until=-1e9;bf=null;forced=null;
        innerWidth=c.width;innerHeight=c.height;outside={floors:c.floors,perches:[]};
        trip.mode=c.position?'rest':'home';trip.legs=[];trip.homing=false;trip.urgent=false;trip.manual=false;trip.parked=!!c.position;
        moveTile(Object.assign({initial:true},c.anchor),true);
        if(c.position){pos.x=c.position.x;pos.y=c.position.y;parkAway();}
        displayRevision=c.revision;plan();break;
      case 'tile':
        if(!c.initial&&!c.keepDocked){cancelWake(true);plan();}
        moveTile(c,c.keepDocked===true);break;
      case 'state':
        if(c.phase==='live'||c.mic){cancelWake();visualWakeUntil=-1e9;}
        a.set({phase:c.phase,mic:c.mic,activity:c.activity});break;
      case 'mute': a.set({phase:'live',mic:!call.mic,activity:'listening'});break;
      case 'end': a.set({phase:'ended',mic:false,activity:'listening'});break;
      case 'coat': a.coat(c.name);break;
      case 'appearance':
        if(!Number.isInteger(c.revision)||c.revision<=appearanceRevision || !Number.isFinite(c.scale)||c.scale<.5||c.scale>2.5)throw Error('Invalid appearance revision or scale');
        a.coat(c.coat);devicePixelRatio=c.scale;appearanceRevision=c.revision;if(c.anchor)moveTile(c.anchor,true);if(c.position&&trip.mode==='rest'){pos.x=c.position.x;pos.y=c.position.y;}if(c.floors&&outside)outside.floors=c.floors;break;
      case 'hunt-geometry-fixture': {
        const x=65,y=88;
        huntCases=[[74,92],[155,15],[-25,15]].map(([px,py])=>capHuntPaw(x,y,px,py));
        break;
      }
      case 'fixture': bellyRoll=null;snap(P[c.pose]); clock=1777; phase.breath=.42; phase.wag=.28; draw();break;
      case 'roll-fixture':
        if(!rollEnabled)break;
        bellyRoll=null;snap(P.sit);startBellyRoll(true);
        bellyRoll.elapsed=clamp(c.at,0,2999);bellyRoll.enjoy=c.enjoy||0;bellyRoll.t=clock-(c.seconds||0)*1000;draw();break;
      case 'hunt-fixture':
        bellyRoll=null;snap(P.sit);clock=1777;doing='hunt';
        {const T=Object.assign({},P.sit,{f1x:c.x||83,f1y:c.y||66,lift1:1});snap(T);}
        draw();break;
      case 'play': if(c.name==='stroll')strollHere();else a.play(c.name);break;
      case 'wake': wakeOnce();break;
      case 'cancel-wake': cancelWake(true);plan();break;
      case 'manual-stroll': strollHere(true,c.panel||home.box);break;
      case 'idle':
        visualWakeUntil=-1e9;plan();a.roam(false);if(trip.mode!=='home')parkAway();
        hunt.until=-1e9;forced=null;bf=null;bfNext=clock+10000;break;
      case 'recall': trip.manual=false;a.roam(false);trip.parkAfterJump=false;trip.parked=false;headHome(true);break;
      case 'pointer': a.pointer(c.x,c.y);break;
      case 'drag':
        hunt.until=-1e9;ptr.on=false;ptr.close=0;ptr.stroke=-1e9;forced=null;bf=null;
        trip.manual=false;trip.mode='drag';trip.parked=false;trip.parkAfterJump=false;trip.legs=[];trip.urgent=false;trip.homing=false;
        pos.x=c.x;pos.y=c.y;break;
      case 'drop':
        if(trip.mode==='drag')parkAway();
        break;
      default: throw Error('Unsupported mock command');
    }
    tick();
  };
  return {
    send:cmd,catalog, advance:t=>{sh.advance(t);tick();}, due:t=>sh.due(t),
    inspect:()=>Object.assign(window.kittenCall.get(),{mode:trip.mode,displayRevision,manualStroll:!!trip.manual,parked:!!trip.parked, clock, x:pos.x,y:pos.y,homeX:home.x,homeY:home.y,
       visualWake:clock<visualWakeUntil,wakeCycle:wakeCycle?wakeCycle.stage:null,roll:bellyRoll?bellyRoll.elapsed:null,hopY:body.y,headAngle:S.nr,huntReach:observedHuntReach,huntCases,ground:GROUND,footX:at().x,footY:at().y, tile:home.box, timer:sh.els.timer.textContent,
       activityLabel:sh.els.activity.textContent, coatCount:COATS.length, appearance:{revision:appearanceRevision,scale:devicePixelRatio,coat:C.name},actualAudio:false,
       lookX:S.gx,lookY:S.gy})
  };
}


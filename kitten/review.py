"""Owner-reviewed Astra vector art on the existing native canvas and host."""
import hashlib,re
from .rig import HERE,slice_between,native_edits

APPROVED=HERE/"TinTin-Astra-approved.html"
SHA="855ae373a8abb3a541b64d4f69e3eb3eacce0a1a1735fc089a06e87c340e4b24"

def program():
    data=APPROVED.read_bytes()
    if hashlib.sha256(data).hexdigest()!=SHA:raise RuntimeError("Approved art hash mismatch")
    html=data.decode("utf-8-sig").replace("\r\n","\n")
    source=re.findall(r"<script>(.*?)</script>",html,re.S)[0]
    # Browser preview-only asset loader, configurator and roll atlas are not
    # part of the native companion. The exact vector poses remain shared.
    source=source[:source.index("const reactions = Object.freeze(")]
    source=source.replace(slice_between(source,"/* ---------- 30-frame","/* ---------- belly roll state"),"const ROLL_TOTAL=3000;let petRollMs=1500;\n")
    source=source.replace(slice_between(source,"function useSpriteForIdle()","function kitten(walled)"),"function useSpriteForIdle(){return false;}\n")
    source=source.replace(slice_between(source,"function drawSpriteFrame(","// TinTin roll."),"")
    source=source.replace(slice_between(source,"  if (idleSprite) {","      g.save(); g.translate(MID, GROUND + body.y);"),"  {\n")
    roll=slice_between(source,"const astraRoll = (() => {","function rollEdge()")
    core=roll[:roll.index("  const cellW=")]
    core=core.replace(slice_between(core,"  const g=document.createElement","  const phase="),"  let g,S,roll;\n")
    core=core.replace("    g.setTransform(3, 0, 0, 3, 0, 0);\n    g.clearRect(0, 0, 132, 96);\n    g.translate(12, -26);\n","")
    core=core.replace("    return g.canvas;\n","")
    core+='''  return function paint(target,event,elapsed,edge) {
    g=target; const t=Math.min(29,clamp(Math.floor(elapsed*30/1000),0,89)/3);
    target.save();target.translate(MID,GROUND);
    const scale=1-.065*ease((t-4)/5)*ease((24-t)/5);
    target.scale(event.face*scale,scale);target.translate(-MID,-GROUND);
    draw(t,t<3?event.entry:edge,event.enjoy||0,(clock-event.t)/1000,event.fromPet&&t<7);
    target.restore();
  };
})();
'''
    source=source.replace(roll,core)
    source=source.replace("if(next.phase!=='live'){stopReaction();bellyRoll=null;resetPet()}","if(next.phase!=='live' && call.phase==='live'){bellyRoll=null;resetPet()}")
    source=source.replace("function rollTime(r){return r.elapsed ?? clock-r.t}","function rollTime(r){return r.elapsed==null?clock-r.t:r.elapsed}")
    source=source.replace("bellyRoll?.enjoy||0","bellyRoll ? bellyRoll.enjoy||0 : 0").replace("still?.3","still ? .3").replace("white===base?.10","white===base ? .10").replace("o.far?.16","o.far ? .16")
    # A specific multiline/native-incompatible object copy, plus flat copies.
    source=source.replace("drawLeg({...L,limb:[...L.shoulder,...L.limb],grad:L.shoulderShade},.25);","drawLeg(Object.assign({},L,{limb:[...L.shoulder,...L.limb],grad:L.shoulderShade}),.25);")
    source=source.replace("return {...base,limb,paw,lift,fx:","return Object.assign({},base,{limb,paw,lift,fx:").replace("showPad:(1-foldIn)*ease((-uy-.05)/.75)*ease((lift-.28)/.55)};","showPad:(1-foldIn)*ease((-uy-.05)/.75)*ease((lift-.28)/.55)});")
    pattern=r"\{\s*\.\.\.([A-Za-z][\w.]*(?:\[[a-z]+\])?)\s*(?:,\s*([^{}]*?))?\s*}"
    source=re.sub(pattern,lambda m:"Object.assign({}, "+m[1]+", {"+(m[2] or "")+"})",source)
    source=source.replace("Object.fromEntries","entriesObject").replace("clamp(devicePixelRatio || 1, 1, 2)","clamp(devicePixelRatio || 1, .5, 2.5)").replace(".flatMap(q => [q.left, q.right, q.top])",".reduce((a,q)=>a.concat([q.left,q.right,q.top]),[])")
    # Preserve the same native ground, collision, routing, wake and sleep cap.
    for before,after in native_edits():
        if before.startswith(("  const f = S.face, d =", "T.cx += lean", "reach(1 + k % 2")):continue # replaced by reviewed geometry
        if before=="travel(d); flutter(d);":
            before="travel(d); tickPet(now()); flutter(d);"
            after=after.replace("advanceWake(); flutter(d);","advanceWake(); tickPet(now()); flutter(d);")
        if before=="if (goal !== 'sit' && trip.mode !== 'home') { headHome(true); return; }":pass
        if before.startswith("if (t > 1800 && named.back)"):
            if before not in source:continue
        if before.startswith("roam(on)"):continue # see native API below
        if source.count(before)!=1:raise RuntimeError("Approved native patch anchor changed: "+before[:100])
        source=source.replace(before,after)
    source=source.replace("if (dir.node === 'sleep' && clock - dir.t > 2500 && dt < 30)","if (!bellyRoll && dir.node === 'sleep' && clock - dir.t > 2500 && dt < 30)")
    source=source.replace("const x=ox+(dx-ox)*scale,y=oy+(dy-oy)*scale;","const x=ox+(dx-ox)*scale,y=oy+(dy-oy)*scale;if(doing==='hunt')observedHuntReach=Math.max(observedHuntReach,Math.hypot(x-ox,y-oy));")
    # Instrument the actual rendered geometry (not a synthetic point fixture).
    source=source.replace("      // As the near paw lifts", "      // As the near paw lifts",1)
    source=source.replace("      for (const [L, l] of [[F2, l2], [F1, l1]]) {", "      if(doing==='type')typingPawSeparation=Math.hypot(F2.fx-F1.fx,F2.fy-F1.fy);\n      for (const [L, l] of [[F2, l2], [F1, l1]]) {")
    source=source.replace("function drawBellyRoll(){\n  const elapsed", "function drawBellyRoll(){\n  doing='bellyroll';const elapsed")
    # Native petting is pointer motion, not stationary cursor presence.
    # The reviewed artwork/roll geometry is unchanged.
    source=source.replace("if (bellyRoll && range() && onCat(6) && d>1) bellyRoll.rubAt=clock;",
                          "if(bellyRoll && range() && onCat(6) && d>1){bellyRoll.rubAt=clock;bellyRoll.contact=ms;}")
    source=source.replace("if(over){r.contact=ms;userAt=clock}","if(over && ms-r.contact<STROKE_GAP)userAt=clock;")
    source=source.replace("if(!over || !canBellyRoll()){resetPet();return}","if(!over || !canBellyRoll()){resetPet();ptr.stroke=-1e9;return}")
    source=source.replace("if(ms-pet.start>=180 && (recent || clock>=hunt.until)){", "if(ms-pet.start>=180 && recent){")
    source=source.replace("} else if(ms-pet.touch>650)pet.held=0;", "} else {pet.held=0;pet.last=ms;ptr.stroke=-1e9;}")
    source=source.replace("  if(r.elapsed>=r.total || (still && prev && !r.holding)){", """  if(!stroking && r.fromPet && r.elapsed>=BELLY_REST && !r.recovering && call.phase!=='live' && !call.mic){
    r.recovering=true;visualWakeUntil=clock+4500;dir.nap=false;plan();
  }
  if(r.elapsed>=r.total || (still && prev && !r.holding)){""")
    source=source.replace("bellyRoll=null;ptr.stroke=-1e9;userAt=clock;resetPet();resumeReaction();", """bellyRoll=null;ptr.stroke=-1e9;userAt=clock;resetPet();resumeReaction();
    if(r.fromPet && call.phase!=='live' && !call.mic){postPetUntil=visualWakeUntil=clock+2200;dir.nap=false;plan();}""")
    source=source.replace("  } else if (n === 'sit' && trip.mode !== 'jump' && summoned()", """  } else if (clock<postPetUntil && n==='sit' && !trip.urgent && call.phase!=='live' && !call.mic) {
    doing='curious';look=false;T.ask=.6;T.ear=.28;T.earR-=.25;T.lid=1;T.dil=1.05;
    T.nr=9*Math.sin((postPetUntil-clock)/720);T.gx=.4;T.gy=-.12;wag=5;wagHz=.32;
  } else if (n === 'sit' && trip.mode !== 'jump' && summoned()""")
    source=source.replace("  Object.assign(call, next); render(); plan();", """  if(next.phase==='live' && (next.phase!==call.phase || next.activity!==call.activity || next.mic!==call.mic)){
    postPetUntil=-1e9;bellyRoll=null;resetPet();ptr.stroke=-1e9;
  }
  Object.assign(call, next); render(); plan();""")
    # Do not let an old stationary pointer start spontaneous butterfly/groom
    # motion during this explicit one-shot wake or recovery cue.
    source=source.replace("const playful = () => settled() && !joy", "const playful = () => settled() && !joy && !wakeCycle && clock>=postPetUntil")
    source=source.replace("pet.touch=ms;pet.rub=0;", "pet.touch=ms;pet.rub=0;postPetUntil=-1e9;")
    # Butterfly is an occasional host-scheduled idle event, never a mouse
    # reaction. Reuse the authored flight, nose pose and swat for the catch.
    source=source.replace("if (!bf) {\n    if (playful() && !bellyRoll && clock > bfNext && hunt.until < clock && (act('butterfly') || ptr.close && clock - ptr.close > 1300 && clock - ptr.stroke > 900 && clock > type.until))", "if(!idleButterfly){bf=null;return;}\n  if (!bf) {\n    if (playful() && !bellyRoll && clock > bfNext && hunt.until < clock && act('butterfly') && clock > type.until)")
    source=source.replace("keep = playful() && !bellyRoll && (act('butterfly') || ptr.close)", "keep = playful() && !bellyRoll && idleButterfly && act('butterfly')")
    source=source.replace("if (bf.mode === 'nose' && age > 8.2) bf.mode = 'out';", "if(bf.mode==='nose' && age>8.2)bf.mode='catch';if(age>8.85){stopIdleButterfly();if(!manualAwake)visualWakeUntil=-1e9;plan();return;}")
    source=source.replace("  else { const c = act('butterfly') || !ptr.close ? { x: 84, y: 40 } : { x: ptr.px - pos.x, y: ptr.py - pos.y };", "  else if(bf.mode==='catch'){const i=(clock-bf.t)%860<430?2:1;tx=pos.x+X(S['f'+i+'x']);ty=pos.y+S['f'+i+'y'];k=60;}\n  else { const c={x:84,y:40};")
    source=source.replace("if (bf.mode === 'out' && bf.y < pos.y - 22) { bf = null; bfNext = clock + 5000; if (act('butterfly')) forced = null; }", "if(bf.mode==='out' && bf.y<pos.y-22){stopIdleButterfly();if(!manualAwake)visualWakeUntil=-1e9;plan();}")
    source=source.replace("  const near = Math.hypot(ptr.x - 66, ptr.y - 72)", "  if(idleButterfly&&d>1&&huntRange()){stopIdleButterfly();if(!manualAwake)visualWakeUntil=-1e9;plan();}\n  const near = Math.hypot(ptr.x - 66, ptr.y - 72)")
    source=source.replace("  if (name === 'bellyroll')", "  if(name==='butterfly'&&!idleButterfly)return false;\n  if (name === 'bellyroll')",1)
    source=source.replace("postPetUntil=-1e9;bellyRoll=null;resetPet();ptr.stroke=-1e9;", "postPetUntil=-1e9;stopIdleButterfly();bellyRoll=null;resetPet();ptr.stroke=-1e9;")
    # The browser demo used the call panel as a perch. The native companion
    # has real monitor work-area floors and separate tile collision guards.
    source=source.replace("let roaming = !bare || overlay, outside = null;", "let roaming=false,outside=null;")
    source=source.replace(slice_between(source,"function ground(reach)","/* ---------- pointer, petting"),"""function ground(reach){const p=at(),screen=floorAt(p.x),margin=Math.ceil(62*devicePixelRatio);return [Math.max(p.x-reach,screen?screen.left+margin:margin),Math.min(p.x+reach,screen?screen.right-margin:innerWidth-margin)];}

""")
    source=source.replace(slice_between(source,"function stroll() {","function headHome(urgent)"),"function stroll(){return false;}\n")
    source=source.replace(slice_between(source,"function headHome(urgent)","function next()"),"""function headHome(urgent){
  if(trip.mode==='home')return;trip.urgent=trip.urgent||urgent;if(trip.homing)return;
  trip.homing=true;const b=home.box,p=trip.mode==='jump'?trip.leg.jump:at(),den=home.x+MID,low=home.y+GROUND;
  const side=p.x<b.left+b.width/2?-1:1, destSide=den<b.left+b.width/2?-1:1, margin=Math.ceil(62*devicePixelRatio);
  const fy=floorY(p.x),screen=floorAt(den);trip.legs=[];
  if(Math.abs(p.y-fy)>3)trip.legs.push({jump:{x:p.x,y:fy}});
  if(side===destSide||b.bottom<=low-GROUND*devicePixelRatio-4||floorAt(p.x)!==screen){trip.legs.push(...cross(p.x,den));}
  else{
    const approach=clamp(side<0?b.left-margin:b.right+margin,screen.left+margin,screen.right-margin);
    trip.legs.push(...cross(p.x,approach),{jump:{x:den,y:low},h:Math.max(28,Math.min(110,low-(screen.ceiling||0)-GROUND*devicePixelRatio-8))});
  }
  if(trip.mode!=='jump')next();
}
""")
    # Only cursor-catching jumps: sqrt(2) launch velocity doubles the home
    # ballistic hop height. The roaming pounce keeps one monitor and a real
    # floor landing, with a larger arc and duration proportional to height.
    source=source.replace("body.v = -127.3;", "body.v = -180;")
    source=source.replace("const x = act('hunt') ? at().x + (S.face < 0 ? -110 : 110) : ptr.px; trip.legs.unshift({ rest: 1400 }); trip.legs.unshift({ jump: { x: clamp(x, ...ground(210)), y: at().y }, h: 69, pounce: 1 });", "const x=act('hunt')?at().x+(S.face<0?-220:220):ptr.px,target=clamp(x,...ground(420)),landing=floorY(target);trip.legs.unshift({rest:1400});trip.legs.unshift({jump:{x:target,y:landing},h:Math.max(24,Math.min(138,Math.min(at().y,landing)-((floorAt(target)||{}).ceiling||0)-GROUND*devicePixelRatio-10)),pounce:1});")
    source=source.replace("leg.ms = clamp(340 + d * .9, 470, 1050);", "leg.ms = leg.pounce ? clamp((340+d*.9)*1.414,665,1485) : clamp(340+d*.9,470,1050);")
    # No reaction bindings, global keys, browser storage or synthetic audio.
    source+='''
function poseActivity(){return call.activity;}
function resumeReaction(){}
window.kittenCall=Object.freeze({name:NAME,set,done,typing,hear,play,coat,desktop,pointer:moved,
 get:()=>Object.assign({},call,{elapsed:Math.floor(((stopped||now())-t0)/1000),pose:dir.node,doing,out:trip.mode!=='home',coat:C.name}),
 roam(on){roaming=!!on;}, reduceMotion(on){forceReduced=!!on;wake();}});
snap(P.sleep);coat('Ginger Cream');measure();render();plan();wake();
'''
    shim=(HERE/"canvas_shim.js").read_text(encoding="utf-8-sig")
    adapter=(HERE/"rig_adapter.js").read_text(encoding="utf-8-sig")
    adapter=adapter.replace("  let bellyRoll=null,petLast=-1e9,petHeld=0;\n","")
    adapter=adapter.replace(slice_between(adapter,"  function rollEdge()","  const catalog="),"")
    adapter=adapter.replace("bellyRoll=null;petHeld=0;","bellyRoll=null;resetPet();")
    adapter=adapter.replace("let observedHuntReach=0,", "let postPetUntil=-1e9,typingPawSeparation=0,observedHuntReach=0,")
    adapter=adapter.replace("huntReach:observedHuntReach,", "huntReach:observedHuntReach,typingPawSeparation,petProgress:pet.progress,stroking:clock-ptr.stroke<250,postPet:clock<postPetUntil,rollHolding:!!(bellyRoll&&bellyRoll.holding),")
    adapter=adapter.replace("bellyRoll=null;resetPet();cancelWake", "bellyRoll=null;resetPet();postPetUntil=-1e9;visualWakeUntil=-1e9;ptr.stroke=-1e9;cancelWake")
    # Double-click starts with the same curious cue, then the original
    # stretch/walk/return sequence. Parked cats wake without being rehomed.
    adapter=adapter.replace("visualWakeUntil=clock+8000;", "visualWakeUntil=clock+8000;postPetUntil=clock+1600;bf=null;hunt.until=-1e9;forced=null;washT=-1e9;")
    adapter=adapter.replace("wakeCycle={stage:'stretch',started:clock};", "wakeCycle={stage:'curious',started:clock};")
    adapter=adapter.replace("visualWakeUntil=clock+15000;\n      dir.nap=true;", "visualWakeUntil=clock+15000;\n      dir.nap=false;")
    adapter=adapter.replace("function cancelWake(keepAwake=false){\n    if(!wakeCycle)return;", "function cancelWake(keepAwake=false){\n    postPetUntil=-1e9;if(!wakeCycle)return;")
    adapter=adapter.replace("if(wakeCycle.stage==='stretch'&&dir.node==='sit'", "if(wakeCycle.stage==='curious'&&clock>=postPetUntil){wakeCycle.stage='stretch';dir.nap=true;dir.q=['stretch','stand','sit'];step();}else if(wakeCycle.stage==='stretch'&&dir.node==='sit'")
    adapter=adapter.replace("wakeCycle=null;visualWakeUntil=-1e9;bellyRoll=null;", "wakeCycle=null;postPetUntil=-1e9;visualWakeUntil=-1e9;bellyRoll=null;")
    # Native host sends only these bounded visual cues after a quiet interval.
    adapter=adapter.replace("function wakeOnce(){", "function wakeOnce(lookOnly=false){")
    adapter=adapter.replace("visualWakeUntil=clock+8000;postPetUntil=clock+1600;", "visualWakeUntil=clock+(lookOnly?3200:8000);postPetUntil=clock+1600;if(lookOnly)dir.nap=false;")
    adapter=adapter.replace("if(call.phase!=='live'&&!call.mic&&trip.mode==='home'){", "if(!lookOnly&&call.phase!=='live'&&!call.mic&&trip.mode==='home'){")
    adapter=adapter.replace("p.x+side*100,", "p.x+side*(wakeCycle.distance||100),")
    adapter=adapter.replace("case 'wake': wakeOnce();break;", "case 'wake': wakeOnce();break;case 'idle-wake': wakeOnce(!c.stroll);if(wakeCycle)wakeCycle.distance=rnd(80,140);break;case 'idle-cancel': cancelWake();postPetUntil=visualWakeUntil=-1e9;plan();break;")
    # Explicit user activity keeps the kitten awake for five real minutes;
    # automatic background check-ins still return to sleep promptly.
    adapter=adapter.replace("let postPetUntil=-1e9,", "let manualAwake=false,userAwakeUntil=-1e9,postPetUntil=-1e9,")
    adapter=adapter.replace("function wakeOnce(lookOnly=false){", "function wakeOnce(lookOnly=false,automatic=false){manualAwake=!automatic;if(manualAwake)userAwakeUntil=now()+300000;")
    adapter=adapter.replace("visualWakeUntil=clock+(lookOnly?3200:8000);", "visualWakeUntil=manualAwake?Infinity:clock+(lookOnly?3200:8000);")
    adapter=adapter.replace("visualWakeUntil=clock+15000;", "visualWakeUntil=manualAwake?Infinity:clock+15000;")
    adapter=adapter.replace("postPetUntil=-1e9;if(!wakeCycle)return;", "postPetUntil=-1e9;if(!keepAwake)manualAwake=false;if(!wakeCycle)return;")
    adapter=adapter.replace("visualWakeUntil=keepAwake?clock+4000:-1e9;", "visualWakeUntil=keepAwake?(manualAwake?Infinity:clock+4000):-1e9;")
    adapter=adapter.replace("wakeCycle=null;visualWakeUntil=-1e9;plan();", "wakeCycle=null;if(!manualAwake)visualWakeUntil=-1e9;plan();")
    adapter=adapter.replace("wakeOnce(!c.stroll);", "wakeOnce(!c.stroll,true);")
    adapter=adapter.replace("case 'idle-cancel': cancelWake();postPetUntil=visualWakeUntil=-1e9;", "case 'idle-cancel': cancelWake();manualAwake=false;postPetUntil=visualWakeUntil=-1e9;")
    adapter=adapter.replace("case 'idle':\n        visualWakeUntil=-1e9;", "case 'idle':\n        manualAwake=false;visualWakeUntil=-1e9;")
    adapter=adapter.replace("wakeCycle=null;postPetUntil=-1e9;visualWakeUntil=-1e9;", "wakeCycle=null;manualAwake=false;postPetUntil=-1e9;visualWakeUntil=-1e9;")
    adapter=adapter.replace("postPet:clock<postPetUntil,", "postPet:clock<postPetUntil,manualAwake,userAwakeRemaining:manualAwake?Math.max(0,userAwakeUntil-now()):0,")
    source=source.replace("if (range()) userAt = clock;", "if(range()){userAt=clock;if(manualAwake&&d>1&&onCat(6))userAwakeUntil=now()+300000;}")
    source=source.replace("r.recovering=true;visualWakeUntil=clock+4500;", "r.recovering=true;visualWakeUntil=manualAwake?Infinity:clock+4500;")
    source=source.replace("postPetUntil=visualWakeUntil=clock+2200;", "postPetUntil=clock+2200;manualAwake=true;userAwakeUntil=now()+300000;visualWakeUntil=Infinity;")
    source=source.replace("if(visualWakeUntil>0&&clock>=visualWakeUntil)", "if((manualAwake&&now()>=userAwakeUntil)||(visualWakeUntil>0&&clock>=visualWakeUntil))")
    adapter=adapter.replace("if(!wakeCycle)return;\n    if(call.phase==='live'||call.mic)", "if(!wakeCycle)return;\n    if(manualAwake&&clock-wakeCycle.started>15000){cancelWake(true);plan();return;}\n    if(call.phase==='live'||call.mic)")
    adapter=adapter.replace("    switch(c.action){", "    if(['drag','manual-stroll','recall'].includes(c.action)&&!c.automatic&&call.phase!=='live'&&!call.mic){manualAwake=true;userAwakeUntil=now()+300000;visualWakeUntil=Infinity;plan();}\n    switch(c.action){",1)
    adapter=adapter.replace("hunt.until=-1e9;forced=null;bf=null;bfNext=clock+10000;break;", "hunt.until=-1e9;forced=null;bf=null;bfNext=clock+10000;plan();break;")
    adapter=adapter.replace("let manualAwake=false,", "let idleButterfly=false,manualAwake=false,")
    adapter=adapter.replace("  function wakeOnce(lookOnly=false,automatic=false){", "  function stopIdleButterfly(){idleButterfly=false;bf=null;bfNext=clock+5000;if(forced&&forced.name==='butterfly')forced=null;}\n  function wakeOnce(lookOnly=false,automatic=false){stopIdleButterfly();")
    adapter=adapter.replace("case 'idle-wake': wakeOnce(!c.stroll,true);if(wakeCycle)wakeCycle.distance=rnd(80,140);break;", "case 'idle-wake': wakeOnce(!c.stroll,true);if(wakeCycle)wakeCycle.distance=rnd(80,140);if(c.butterfly&&!call.mic&&call.phase!=='live'&&trip.mode==='home'){idleButterfly=true;bfNext=clock;visualWakeUntil=clock+12000;forced={name:'butterfly',t:clock,until:clock+12000};}break;")
    adapter=adapter.replace("case 'idle-cancel': cancelWake();", "case 'idle-cancel': stopIdleButterfly();cancelWake();")
    adapter=adapter.replace("bellyRoll=null;resetPet();postPetUntil=-1e9;", "stopIdleButterfly();bellyRoll=null;resetPet();postPetUntil=-1e9;")
    adapter=adapter.replace("wakeCycle=null;manualAwake=false;postPetUntil=-1e9;", "stopIdleButterfly();wakeCycle=null;manualAwake=false;postPetUntil=-1e9;")
    adapter=adapter.replace("rollHolding:!!(bellyRoll&&bellyRoll.holding),", "rollHolding:!!(bellyRoll&&bellyRoll.holding),butterflyMode:bf?bf.mode:null,idleButterfly,")
    adapter=adapter.replace("case 'idle-cancel': stopIdleButterfly();", "case 'idle-butterfly': if(manualAwake&&call.phase!=='live'&&!call.mic&&trip.mode==='home'){idleButterfly=true;bfNext=clock;forced={name:'butterfly',t:clock,until:clock+12000};}break;case 'butterfly-cancel': stopIdleButterfly();break;case 'idle-cancel': stopIdleButterfly();")
    adapter=adapter.replace("if(trip.mode==='drag')parkAway();", "if(trip.mode==='drag'){parkAway();if(c.automatic)plan();}")
    # The native dock is a cat-only viewport, not the browser panel. Allow
    # the same bounded cat-relative chase range as a parked cat, above/left too.
    source=source.replace(slice_between(source,"function huntRange(){","function moved(x, y)"),"function huntRange(){return ptr.on && Math.hypot(ptr.x-66,ptr.y-80)<230;}\n")
    # Initial home starts awake; by design it never opens any audio device.
    adapter=adapter.replace("case 'world': a.desktop({floors:c.floors,perches:[]}); break;", "case 'world': a.desktop({floors:c.floors,perches:[]});manualAwake=true;userAwakeUntil=now()+300000;visualWakeUntil=Infinity;dir.nap=false;plan();break;")
    # Only actual pointer motion on the kitten wakes/resets the five-minute
    # inactivity deadline. A distant or stationary cursor does not wake it.
    source=source.replace("if(range()){userAt=clock;if(manualAwake&&d>1&&onCat(6))userAwakeUntil=now()+300000;}", "if(range()){userAt=clock;if(d>1&&onCat(6)&&call.phase!=='live'&&!call.mic){const wasAwake=manualAwake;manualAwake=true;userAwakeUntil=now()+300000;visualWakeUntil=Infinity;if(!wasAwake){dir.nap=false;plan();}}}")
    source=source.replace("hunt.until=clock+1400;userAt=clock;ptr.stroke=-1e9;", "hunt.until=clock+1400;userAt=clock;ptr.stroke=-1e9;if(call.phase!=='live'&&!call.mic){manualAwake=true;userAwakeUntil=now()+300000;visualWakeUntil=Infinity;}")
    # Existing in-place animation choices only; parked cats never run an
    # autonomous stretch-to-walk ritual or home relocation.
    adapter=adapter.replace("wakeOnce(!c.stroll,true);if(wakeCycle)wakeCycle.distance=rnd(80,140);", "wakeOnce(!(c.stroll||c.stretch),true);if(wakeCycle){wakeCycle.distance=rnd(80,140);wakeCycle.stretchOnly=!!c.stretch;}if(c.roll&&!call.mic&&call.phase!=='live')a.play('bellyroll');")
    adapter=adapter.replace("if((x-p.x)*side>28&&Math.abs(p.y-floorY(p.x))<3){", "if(!wakeCycle.stretchOnly&&(x-p.x)*side>28&&Math.abs(p.y-floorY(p.x))<3){")
    # Genuine owner movement during an autonomous check-in must not be reset
    # by its cancellation packet arriving just after the pointer packet.
    adapter=adapter.replace("case 'idle-cancel': stopIdleButterfly();cancelWake();manualAwake=false;postPetUntil=visualWakeUntil=-1e9;plan();", "case 'idle-cancel': stopIdleButterfly();if(c.keepOwner&&manualAwake){cancelWake(true);plan();}else{cancelWake();manualAwake=false;postPetUntil=visualWakeUntil=-1e9;plan();}")
    adapter=adapter.replace("/* REACH_LIMIT */","21.5").replace("/* ROLL_ENABLED */","true").replace("/* ASTRA_ROLL */","")
    return "((makeShim)=>{"+adapter.replace("/* ORIGINAL */",source)+"})("+shim+")"
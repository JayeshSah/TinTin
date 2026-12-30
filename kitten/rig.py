"""Load the authoritative local original using the reviewed native Qt compatibility shim. No web engine."""
import hashlib
import os
import re
from pathlib import Path
HERE=Path(__file__).resolve().parent
ORIGINAL=HERE/"TinTin-original.html"
ORIGINAL_SHA="8a9230f944894317e0626aa470fb5468070db4b18f3efa0c047f5d27a846ac2c"
ASTRA=HERE/"TinTin-Astra-candidate.html"
ASTRA_SHA="d21f61d5a862b25b7be649e99317e2a795dab4c16fd6d22fb3e0e55f7a2c6481"

def short_paws(candidate):
    start=candidate.index("function leg(")
    end=candidate.index("function sheet(",start)
    block=candidate[start:end]
    # QV4 compatibility + the owner's narrower, straighter cursor-reaching pose.
    block=block.replace("{...o,side:o.side+sep}","Object.assign({},o,{side:o.side+sep})")
    block=block.replace("return {...base,limb,paw,lift,fx:mix(base.fx,px,w),fy:mix(base.fy,py,w),",
                        "return Object.assign({},base,{limb,paw,lift,fx:mix(base.fx,px,w),fy:mix(base.fy,py,w),")
    block=block.replace("showPad:ease((-uy-.05)/.75)*ease((lift-.28)/.55)};",
                        "showPad:ease((-uy-.05)/.75)*ease((lift-.28)/.55)});")
    block=block.replace("  const base=leg(ax,ay,fx,fy,0,", "  if(doing==='hunt'&&lift>.02){const q=capHuntPaw(ax,ay,fx,fy);fx=q[0];fy=q[1];observedHuntReach=Math.max(observedHuntReach,Math.hypot(fx-ax,fy-ay));}\n  const base=leg(ax,ay,fx,fy,0,")
    block=block.replace("const bend=Math.min(8.7,Math.sqrt(Math.max(0,10.65**2-.25*d*d)));",
                        "const bend=Math.min(8.7,Math.sqrt(Math.max(0,10.65**2-.25*d*d)))*(doing==='hunt'?.35:1);")
    # Keep the actual rendered paw cap and exact authored toe/wrist connection.
    return block.replace("doing==='hunt'?.35:1","doing==='hunt' ? .35 : 1")


def slice_between(text, first, last, *, reverse=False):
    a=text.rindex(first) if reverse else text.index(first)
    return text[a:text.index(last,a)]

def astra_art(source,candidate):
    # Directly reuse the restored browser study's normal art. Browser-only
    # sprite cache/progress UI are not used in the lightweight renderer.
    coat=slice_between(candidate,"const COATS =","/* ---------- poses:")
    coat=coat.replace("B={...BUILD[build], fluff:softness, tail:BUILD[build].tail+.20, head:BUILD[build].head+(build==='kitten'?0:.028)};",
                      "B=Object.assign({},BUILD[build],{fluff:softness,tail:BUILD[build].tail+.20,head:BUILD[build].head+(build==='kitten'?0:.028)});")
    source=source.replace(slice_between(source,"const COATS =","/* ---------- poses:"),coat,1)
    source=source.replace(slice_between(source,"function leg(","function sheet("),short_paws(candidate),1)
    normal=slice_between(candidate,"function kitten(walled)","function drawSpriteFrame")
    normal=normal.replace("const idleSprite = useSpriteForIdle();","const idleSprite = false;")
    start=normal.index("  if (idleSprite) {")
    end=normal.index("      g.save();",start)
    normal=normal[:start]+normal[end:]
    normal=normal.replace("      g.restore();\n  }\n\n  marks(nx);","      g.restore();\n\n  marks(nx);",1)
    start=normal.index("  if (pet.progress")
    end=normal.rindex("  g.restore();\n  if (bf)")
    normal=normal[:start]+normal[end:]
    normal=normal.replace("{ ...L, grad: C.kind === 'points' ? C.sock : C.cream }","Object.assign({},L,{grad:C.kind === 'points' ? C.sock : C.cream})")
    source=source.replace(slice_between(source,"function kitten(walled)","function keys("),normal,1)
    source=source.replace(slice_between(source,"function drawHead(","function marks(nx)",reverse=True),
                          slice_between(candidate,"function drawHead(","function marks(nx)",reverse=True),1)
    marks=slice_between(candidate,"function marks(nx)","function repaint()")
    marks=marks.replace("bellyRoll?.enjoy||0","bellyRoll ? bellyRoll.enjoy||0 : 0").replace("still?.3","still ? .3")
    source=source.replace(slice_between(source,"function marks(nx)","function repaint()"),marks,1)
    return source

def astra_roll(candidate):
    # Preserve all authored torso, head, limb-chain and recovery keys. Draw
    # the geometry directly in the existing Qt canvas; no atlas or browser.
    core=slice_between(candidate,"const astraRoll = (() => {","  const cellW=")
    begin=core.index("  const g=document.createElement")
    end=core.index("  const phase=",begin)
    core=core[:begin]+"  let g,S,roll;\n"+core[end:]
    core=core.replace("Object.fromEntries","entriesObject")
    core=core.replace("{...B2,visibleFrom:mix(.94,.25,reach)}","Object.assign({},B2,{visibleFrom:mix(.94,.25,reach)})")
    core=core.replace("{...F2,visibleFrom:mix(.94,.27,reach)}","Object.assign({},F2,{visibleFrom:mix(.94,.27,reach)})")
    core=core.replace("{ ...SIT, tailDrop: 0, pelvis, shoulder }","Object.assign({},SIT,{tailDrop:0,pelvis,shoulder})")
    core=core.replace("    g.setTransform(3, 0, 0, 3, 0, 0);\n    g.clearRect(0, 0, 132, 96);\n    g.translate(12, -26);\n","")
    return core+"""
  return function paint(target,event,elapsed,edge) {
    g=target;
    const frame=clamp(Math.floor(elapsed*30/1000),0,89), t=Math.min(29,frame/3);
    const love=event.enjoy||0, seconds=(clock-event.t)/1000;
    target.save();target.translate(MID,GROUND);
    const scale=1-.065*ease((t-4)/5)*ease((24-t)/5);
    target.scale(event.face*scale,scale);target.translate(-MID,-GROUND);
    draw(t,t<3?event.entry:edge,love,seconds);
    target.restore();
  };
})();
"""

def native_edits():
    return (
        # The slow sleeping layer changes little between frames. Keep actual
        # breathing time; animate everything else at the original rate.
        ("sleep: 90, loaf: 90", "sleep: 140, loaf: 90"),
        ("const d = clamp(dt, 0, 100); clock += d;", "const d = clamp(dt, 0, calm && doing==='sleep' ? 200 : 100); clock += d;"),
        # A manual stroll is a visual action, never a fake mic/unmute state.
        ("const goal = call.phase", "const goal = (trip.urgent && !trip.homing) || clock < visualWakeUntil ? 'sit' : call.phase"),
        ("travel(d); flutter(d);", "if(visualWakeUntil>0&&clock>=visualWakeUntil){cancelWake();visualWakeUntil=-1e9;plan();}travel(d); advanceWake(); flutter(d);"),
        ("  if (trip.mode === 'walk' && !trip.urgent && !paused() && ptr.vel < 2", "  if(wakeCycle&&clock-wakeCycle.started>200&&on&&range()&&d>1){cancelWake(true);plan();}\n  if (trip.mode === 'walk' && !trip.urgent && !paused() && ptr.vel < 2"),
        ("trip.legs = []; trip.mode = 'home'; bf = null;", "trip.legs = []; if(trip.mode!=='home') parkAway(); bf = null;"),
        ("if (goal !== 'sit' && trip.mode !== 'home') { headHome(true); return; }", "if(goal!=='sit' && trip.mode!=='home' && trip.mode!=='drag' && !trip.homing){if(trip.mode==='jump'){trip.parkAfterJump=true;return;}parkAway();}"),
        # Explicit stroll should be visible for several seconds, not a sprint.
        ("v = trip.urgent ? 190 : trip.homing ? 78 : 54;", "v = (trip.manual || wakeCycle && wakeCycle.stage==='walk') ? 58 : trip.urgent ? 190 : trip.homing ? 78 : 54;"),
        ("fast = trip.urgent || trip.homing;", "fast = !(trip.manual || wakeCycle && wakeCycle.stage==='walk') && (trip.urgent || trip.homing);"),
        # Continuous walk on adjacent monitors sharing the desktop floor;
        # the original jump remains when the taskbar/work-area heights differ.
        ("const edge = way > 0 ? floorAt(x).right : floorAt(x).left; if (floorAt(edge + way * 60) === floorAt(x)) break;",
         "const current=floorAt(x),edge=way>0?current.right:current.left,dest=floorAt(edge+way*60);if(dest===current)break;if(Math.abs(dest.top-current.top)<1&&Math.abs((way>0?dest.left:dest.right)-edge)<1){x=edge+way*60;continue;}"),
        # On an unobstructed ground side, Recall walks directly to the dock
        # rather than jumping onto the call controls first.
        ("if (!top && side < 0 && Math.abs(low - floorY(den)) < 4)",
         "if (!top && (side===(den<b.left+b.width/2?-1:1) || b.bottom<=low-GROUND*devicePixelRatio-4) && Math.abs(low-floorY(den))<4)"),
        ("const leg = trip.leg = trip.legs.shift(); trip.t = clock; trip.from = at();", "if(trip.parkAfterJump&&!trip.homing){parkAway();plan();return;}const leg = trip.leg = trip.legs.shift(); trip.t = clock; trip.from = at();"),
        ("if (!leg) { trip.mode = 'home';", "if(!leg&&!trip.homing){parkAway();plan();return;} if (!leg) { trip.parked=false;trip.mode = 'home';"),
        ("if (leg.home) { trip.mode = 'rest'; headHome(false); return; }", "if(leg.home){parkAway();plan();return;}trip.parked=false;"),
        ("if (t > 1800 && named.back) { named.back = false; headHome(false); }", "if (t > 1800 && named.back) named.back = false;"),
        ("roam(on) { roaming = !!on; if (!on) headHome(false); },", "roam(on) { roaming = !!on; },"),
        ("  g.save(); const sq = clamp(s.sq", "  observedHuntReach=0;g.save(); const sq = clamp(s.sq"),
        ("  const f = S.face, d = Math.hypot(fx - ax, fy - ay)", "  if(doing==='hunt'&&o.side!==undefined&&lift>.02){const q=capHuntPaw(ax,ay,fx,fy);fx=q[0];fy=q[1];observedHuntReach=Math.max(observedHuntReach,Math.hypot(fx-ax,fy-ay));}\n  const f = S.face, d = Math.hypot(fx - ax, fy - ay)"),
        ("T.cx += lean * 4; T.cy -= 1; T.nx += lean * 4;", "const follow=Math.sign(tx-S.nx)*5*ease((Math.abs(tx-S.nx)-18)/40);T.hx+=follow*.45;T.rx+=follow*.35;\n      T.cx += lean * 4+follow; T.cy -= 1; T.nx += lean * 4+follow*.8;"),
        ("reach(1 + k % 2, tx, ty, 1); else reach(1 + k % 2, tx * .4 + S.cx * .6, S.cy + 8, 1);", "reach(1 + k % 2, tx, ty, 1,reachLimit); else reach(1 + k % 2, tx * .4 + S.cx * .6, S.cy + 8, 1,reachLimit);"),

    )

DRAFT_GATE="TINTIN_MARK3_ANIMATION_DRAFT"

def program(draft=None):
    if draft is None:
        draft=os.environ.get(DRAFT_GATE)=="1"
    data = ORIGINAL.read_bytes()
    if hashlib.sha256(data).hexdigest() != ORIGINAL_SHA:
        raise RuntimeError("Authoritative original hash mismatch")
    scripts = re.findall(r"<script>(.*?)</script>", data.decode("utf-8").replace("\r\n","\n"), flags=re.S)
    if len(scripts) != 1:
        raise RuntimeError("Original script not uniquely identified")
    shim = (HERE / "canvas_shim.js").read_text(encoding="utf-8-sig")
    adapter = (HERE / "rig_adapter.js").read_text(encoding="utf-8-sig")
    # QV4 lacks object spread. Convert only the 16 known flat object copies.
    pattern = r"\{\s*\.\.\.([A-Za-z][\w.]*(?:\[[a-z]\])?)\s*(?:,\s*([^{}\n]*?))?\s*}"
    source, count = re.subn(pattern, lambda m: "Object.assign({}, "+m[1]+", {"+(m[2] or "")+"})", scripts[0])
    if count != 16:
        raise RuntimeError(f"Object-spread compatibility inventory changed: {count}")
    if draft:
        astra=ASTRA.read_bytes()
        if hashlib.sha256(astra).hexdigest()!=ASTRA_SHA:
            raise RuntimeError("Restored Astra reference hash mismatch")
        candidate=astra.decode("utf-8-sig").replace("\r\n","\n")
        source=astra_art(source,candidate)
    source = source.replace("Object.fromEntries", "entriesObject")
    source = source.replace("clamp(devicePixelRatio || 1, 1, 2)", "clamp(devicePixelRatio || 1, .5, 2.5)")
    source = source.replace(".flatMap(q => [q.left, q.right, q.top])", ".reduce((a,q)=>a.concat([q.left,q.right,q.top]),[])")
    # Owner policy: only explicit Recall may enter the original homing route.
    edits = native_edits()
    if draft:
        edits += (
            ("body.v = -95;", "body.v = -120;"),
            ("function stroll() {", "function stroll() { if(bellyRoll)return false;"),
            ("&& !joy && !bf && trip.mode !== 'jump'", "&& !joy && !bf && !bellyRoll && trip.mode !== 'jump'"),
            ("if (dir.node === 'sleep' && clock - dir.t > 2500 && dt < 30)", "if (!bellyRoll && dir.node === 'sleep' && clock - dir.t > 2500 && dt < 30)"),
            ("travel(d); advanceWake(); flutter(d);", "travel(d); advanceWake(); advanceBelly(d); flutter(d);"),
            ("  if (trip.mode === 'walk' && !trip.urgent && !paused() && ptr.vel < 2", "  noteBellyPet(ms,d,on&&range());\n  if (trip.mode === 'walk' && !trip.urgent && !paused() && ptr.vel < 2"),
            ("  } else if (n === 'sit' && trip.mode !== 'jump' && summoned() && !joy && !trip.urgent) {",
             "  } else if (bellyRoll) {doing='bellyroll';T.lid=n==='sleep'?0:1;T.smile=1;T.purr=ease((3000-rollTime(bellyRoll))/360);T.zz=0;wag=9;wagHz=.4;look=false;\n  } else if (n === 'sit' && trip.mode !== 'jump' && summoned() && !joy && !trip.urgent) {"),
        )
    for before, after in edits:
        if source.count(before)!=1:
            raise RuntimeError(f"Pinned original patch inventory changed: {before[:80]}")
        source=source.replace(before,after)
    adapter=adapter.replace("/* REACH_LIMIT */","21.5" if draft else "23.5")
    adapter=adapter.replace("/* ROLL_ENABLED */","true" if draft else "false")
    adapter=adapter.replace("/* ASTRA_ROLL */",astra_roll(candidate) if draft else "")
    return "((makeShim)=>{" + adapter.replace("/* ORIGINAL */", source) + "})(" + shim + ")"

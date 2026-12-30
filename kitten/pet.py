"""Optional visual-only Qt companion for the existing Bubble subprocess.

No new call/tile/audio engine. The kitten only observes Bubble state. All
approval/call buttons remain in the original Bubble, not in this renderer.
"""
from __future__ import annotations

import math
import os
import random
import re
import sys
import time

from .desktop_layout import Desktop, Screen, MID, GROUND
from .rig import HERE, ORIGINAL, program

VISUAL_GATE = "TINTIN_MARK3_KITTEN_VISUAL_APPROVED"
VISUAL_SESSION = "TINTIN_MARK3_KITTEN_SESSION"
VISUAL_ACTIONS = ("recall","stroll","idle","close")
ACTIVE_TICK_MS, SLEEP_TICK_MS = 20, 60
DEFAULT_COAT = "Ginger Cream"

def coats():
    # Keep one authoritative data source, not a second hand-maintained palette.
    text = ORIGINAL.read_text(encoding="utf-8")
    match = re.search(r"const COATS = \[(.*?)\n\];", text, re.S)
    if not match:
        raise ValueError("Original coat list unavailable")
    names = re.findall(r"^\s*\['([^']+)',", match.group(1), re.M)
    if len(names) != 15 or len(set(names)) != 15:
        raise ValueError("Original coat catalogue changed")
    return names

def appearance(config):
    coat = config.get("kitten_coat", DEFAULT_COAT)
    scale = config.get("kitten_scale", 1.5)
    if coat not in coats() or type(scale) not in (int, float) or not math.isfinite(scale) or not .5 <= scale <= 1.5:
        raise ValueError("Invalid kitten appearance")
    return coat, float(scale)

def allowed(config, env):
    return config.get("kitten_enabled") is True and env.get(VISUAL_GATE) == "1"

def session_limit(env):
    # Existing owner approval gate still applies. Companion mode must be an
    # explicit per-session choice, never the default for a fresh test launch.
    mode=env.get(VISUAL_SESSION)
    return None if mode=="companion" else 1796 if mode=="30m" else 296

def visual_state(kind):
    if kind in ("idle", "muted", "loading", "stopped"):
        return dict(phase="ready", mic=False, activity="listening")
    activity = {"thinking":"thinking", "working":"working", "say":"speaking",
                "ask":"waiting", "phrase":"waiting", "need":"waiting",
                "error":"error"}.get(kind, "listening")
    return dict(phase="live", mic=kind in ("call", "listening", "heard"), activity=activity)

def blocked_delta(moving, obstacle, dx, dy):
    """Sweep one rectangle against another; stop at contact, no tunnelling."""
    obstacle=obstacle.adjusted(-4,-4,4,4)
    if moving.intersects(obstacle):
        # If a tile morph created overlap, let the user retreat, not enter deeper.
        # Permit only outward components, never a large jump through the other side.
        cx=moving.center().x()-obstacle.center().x()
        cy=moving.center().y()-obstacle.center().y()
        return (dx if dx*cx>=0 else 0.), (dy if dy*cy>=0 else 0.)
    entry,leave=-math.inf,math.inf
    for lo,hi,blo,bhi,v in ((moving.left(),moving.right(),obstacle.left(),obstacle.right(),dx),
                            (moving.top(),moving.bottom(),obstacle.top(),obstacle.bottom(),dy)):
        if v==0:
            if hi<=blo or lo>=bhi:
                return dx,dy
            continue
        a,b=(blo-hi)/v,(bhi-lo)/v
        entry=max(entry,min(a,b));leave=min(leave,max(a,b))
    if 0<=entry<=1 and entry<leave:
        # Keep a subpixel rounding margin when HWND geometry uses integer DIPs.
        t=max(0.,entry-0.01/max(1.,abs(dx),abs(dy)))
        return dx*t,dy*t
    return dx,dy

class Pet:
    def __init__(self, app, body, config, *, offscreen=False):
        from PySide6.QtCore import QTimer, QUrl, Qt, QRectF
        from PySide6.QtGui import QColor, QCursor, QSurfaceFormat
        from PySide6.QtQuick import QQuickView, QQuickWindow

        if offscreen:
            if app.platformName() != "offscreen":
                raise RuntimeError("Offscreen test must not use a physical desktop")
        elif sys.platform != "win32" or app.platformName() != "windows":
            raise RuntimeError("Unsupported native kitten platform")
        self.app, self.body, self.offscreen = app, body, offscreen
        self.coat, self.scale = appearance(config)
        self.cursor = QCursor
        self.closed = False
        self.started = time.monotonic()
        self.limit = session_limit(os.environ)
        self.idle_enabled=self.limit is None and config.get("kitten_legacy_art") is not True
        self.idle_due=time.monotonic()+random.uniform(900,1800)
        self.idle_blocked=True
        self.idle_was_quiet=False
        self.idle_auto_until=0.
        self.idle_auto_awake=False
        self.idle_awake_tried=False
        self.idle_awake_mode=False
        self.focus_quiet=False
        self.drag = self.last_cursor = self.last_anchor = self.last_orb = self.last_kind = None
        self.last_geom = None
        self.initialized = False
        self.last_visibility_reason = None
        self.last_state = None
        self.await_park = False
        self.last_body = self.last_world = None
        self.rect = QRectF
        self.recalling = 0.
        self.stroll_pending = None
        self.appearance_revision = 1
        self.requested_appearance = self.pending_appearance = None
        self.appearance_retry_at = 0.
        self.was_overlap = False
        self.display_due=None
        self.display_revision=0
        self.display_waiting=False
        self.desktop,self.max_area=self.display_inventory()
        w,h=self.desktop.world_size
        screens=app.screens()
        QQuickWindow.setDefaultAlphaBuffer(True)
        self.view = QQuickView()
        self.timer = QTimer()
        fmt = QSurfaceFormat(); fmt.setAlphaBufferSize(8); self.view.setFormat(fmt)
        self.view.setFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.view.setColor(QColor("transparent"))
        self.view.setTitle("TinTin Mark 3 kitten preview")
        self.view.setSource(QUrl.fromLocalFile(str(HERE/"Cat.qml")))
        if self.view.status() != QQuickView.Status.Ready:
            raise RuntimeError([e.toString() for e in self.view.errors()])
        self.root = self.view.rootObject()
        self.root.setProperty("worldWidth", w)
        self.root.setProperty("worldHeight", h)
        self.root.setProperty("scaleFactor", self.scale)
        # Owner-approved Astra set uses the same native QML host. Explicit
        # legacy config is a reversible rollback, never an automatic fallback.
        from .review import program as approved_program
        self.root.setProperty("source", program(draft=False) if config.get("kitten_legacy_art") is True else approved_program())
        home = self.anchor() or self.desktop.home(round(body.orb.x()),round(body.orb.y()),self.scale)
        self.geom(self.desktop.cat_window(home["x"],home["y"],False,self.scale))
        if not offscreen:
            self.guard_native()
        self.pass_through(True)
        self.view.setOpacity(0)
        self.root.action.connect(self.action)
        self.root.dragStart.connect(self.drag_start)
        self.root.dragEnd.connect(self.drag_end)
        app.aboutToQuit.connect(self.close)
        app.screenAdded.connect(self.screen_added)
        app.screenRemoved.connect(self.display_changed)
        for screen in screens:self.watch_screen(screen)
        self.view.show()
        self.verify_bounds()
        self.body.kitten_drag_constraint=self.constrain_tile_drag
        self.timer.timeout.connect(self.tick)
        self.report("started:companion" if self.limit is None else "started:30m" if self.limit==1796 else "started:5m")
        self.timer.start(ACTIVE_TICK_MS)

    def display_inventory(self):
        screens=self.app.screens()
        if not screens or any(not 1<=s.devicePixelRatio()<=2 for s in screens):
            raise RuntimeError("Unsupported DPI")
        desktop=Desktop(tuple(Screen(r.x(),r.y(),r.right()+1,r.bottom()+1)
                              for r in (s.availableGeometry() for s in screens)))
        w,h=desktop.world_size
        if not 360<=w<=10000 or not 300<=h<=5000:
            raise RuntimeError("Unbounded desktop")
        area=.7*min(s.availableGeometry().width()*s.availableGeometry().height()*s.devicePixelRatio()**2 for s in screens)
        return desktop,area

    def watch_screen(self,screen):
        screen.availableGeometryChanged.connect(self.display_changed)
        screen.geometryChanged.connect(self.display_changed)
        screen.logicalDotsPerInchChanged.connect(self.display_changed)

    def screen_added(self,screen):
        self.watch_screen(screen)
        self.display_changed()

    def display_changed(self,*_):
        if self.closed:return
        self.defer_idle()
        self.view.setOpacity(0)
        try:self.pass_through(True)
        except RuntimeError:
            # Native flags could have changed while Windows reassigns a screen.
            # Keep the existing surface hidden and reverify before showing it.
            self.view.hide()
        self.drag=None
        self.display_due=time.monotonic()+.35
        self.display_waiting=False
        self.report("hidden:display_settling")
        self.timer.setInterval(SLEEP_TICK_MS)

    def recover_display(self):
        if time.monotonic()<self.display_due:return False
        self.display_due=time.monotonic()+.5
        old,old_area=self.desktop,self.max_area
        try:
            desktop,area=self.display_inventory()
            d=self.snapshot()
            if not d:return False
            self.desktop,self.max_area=desktop,area
            home=self.anchor()
            if home is None:raise ValueError("No clear dock")
            position=None
            if self.initialized and d.get("mode")!="home":
                ox,oy=old.origin;cx,cy=d["footX"]+ox,d["footY"]+oy
                prior=old._screen_at(cx,cy);screen=desktop._screen_at(cx,cy)
                on_floor=abs(cy-self.floor_level(prior))<3 or d.get("mode") in ("walk","jump")
                cx=max(screen.left+MID*self.scale,min(screen.right-MID*self.scale,cx))
                cy=max(screen.top+GROUND*self.scale,min(self.floor_level(screen),cy))
                if on_floor:cy=self.floor_level(screen)
                nox,noy=desktop.origin
                box=self.control_box()
                candidates=(cx,box.left()-MID*self.scale-6,box.right()+MID*self.scale+6)
                for px in candidates:
                    if not screen.left+MID*self.scale<=px<=screen.right-MID*self.scale:continue
                    trial=dict(x=px-nox-MID,y=cy-noy-GROUND)
                    g=desktop.cat_window(trial["x"],trial["y"],True,self.scale)
                    if not self.footprint(g,True).intersects(box.adjusted(-4,-4,4,4)):
                        position=trial;break
                if position is None:raise ValueError("No clear parked position")
            place=position or home
            g=desktop.cat_window(place["x"],place["y"],position is not None,self.scale)
            # Keep the original HWND; physical size and compositor flags must
            # pass the same guard before the hidden surface may reappear.
            if not (0<g[2]<=390 and 0<g[3]<=345):raise RuntimeError("Kitten escaped bounds")
            self.view.setGeometry(*g);self.last_geom=g
            if not self.offscreen:self.guard_native()
            self.verify_bounds();self.pass_through(True)
            if not self.view.isVisible():self.view.show()
            self.display_revision+=1
            w,h=desktop.world_size
            self.send("display",revision=self.display_revision,width=w,height=h,floors=self.floors(),anchor=home,position=position)
            self.last_world=(place["x"],place["y"]);self.last_body=None
            self.last_anchor=home;self.last_orb=(round(self.body.orb.x()),round(self.body.orb.y()))
            self.await_park=False;self.recalling=0.;self.stroll_pending=None
            self.display_due=None;self.display_waiting=True
            self.report("display:revalidated")
            return False
        except (ValueError,RuntimeError):
            self.desktop,self.max_area=old,old_area
            self.report("hidden:display_unsafe")
            return False

    def defer_idle(self, keep_owner=False):
        if not self.idle_enabled:return
        self.idle_due=time.monotonic()+random.uniform(900,1800)
        self.idle_was_quiet=False
        if self.idle_auto_until and self.initialized:
            self.send("butterfly-cancel" if self.idle_auto_awake else "idle-cancel",keepOwner=bool(keep_owner))
        self.idle_auto_until=0.
        self.idle_auto_awake=False

    def idle_activity(self,d,*,clear,quiet,owner_activity=False):
        """Low-frequency visual-only companion behavior on the existing tick."""
        if not self.idle_enabled:return
        now=time.monotonic()
        awake=bool(d.get("manualAwake"))
        if awake!=self.idle_awake_mode:
            self.idle_awake_mode=awake;self.idle_awake_tried=False;self.idle_was_quiet=False
        if not clear:
            if not self.idle_blocked or self.idle_auto_until:self.defer_idle(keep_owner=owner_activity)
            self.idle_blocked=True
            return
        if self.idle_blocked:
            self.idle_blocked=False
            self.idle_was_quiet=False
        if self.idle_auto_until and self.idle_auto_awake:
            if now>=self.idle_auto_until or (now>=self.idle_auto_until-10 and not d.get("idleButterfly")):
                self.idle_auto_until=0.;self.idle_auto_awake=False
            return
        if self.idle_auto_until:
            # Ignore sleeping snapshot until the queued start has had time to run.
            if now>=self.idle_auto_until or (quiet and now>=self.idle_auto_until-14 and not d.get("visualWake") and not d.get("wakeCycle")):
                self.idle_auto_until=0.;self.idle_was_quiet=False
            else:return
        if awake:
            settled=(d.get("mode")=="home" and d.get("doing") in ("sit","loaf") and not d.get("wakeCycle") and not d.get("roll") and not d.get("stroking"))
            if self.idle_awake_tried or not settled:
                self.idle_was_quiet=False;return
            if not self.idle_was_quiet:
                self.idle_was_quiet=True;self.idle_due=now+random.uniform(90,180);return
            if now>=self.idle_due:
                self.idle_awake_tried=True
                if random.random()>=.85:
                    self.idle_auto_awake=True;self.idle_auto_until=now+12
                    self.send("idle-butterfly");self.report("idle:butterfly")
            return
        if not quiet:
            self.idle_was_quiet=False
            return
        if not self.idle_was_quiet:
            self.idle_was_quiet=True
            self.idle_due=now+random.uniform(900,1800)
            return
        if now>=self.idle_due:
            choice=random.random()
            docked=d.get("mode")=="home"
            stroll=docked and choice<.35
            butterfly=docked and .35<=choice<.55
            roll=.55<=choice<.73
            stretch=docked and .73<=choice<.88
            self.idle_due=now+random.uniform(900,1800)
            self.idle_auto_until=now+16.
            self.send("idle-wake",stroll=stroll,butterfly=butterfly,roll=roll,stretch=stretch)
            self.report("idle:stroll" if stroll else "idle:butterfly" if butterfly else "idle:roll" if roll else "idle:stretch" if stretch else "idle:look")

    def control_box(self):
        # Reserve the tile's morph envelope, not a one-frame-old shape.
        shape = self.body.shape
        goal = getattr(self.body,"goal",None)
        return shape.united(goal) if goal is not None and goal.isValid() else shape

    def floor_level(self,screen):
        # The taskbar/work-area edge is the real floor. A small inset keeps
        # paws and their existing shadow over the usable desktop.
        return screen.bottom-math.ceil(4*self.scale)

    def floors(self):
        ox,oy=self.desktop.origin
        return [dict(left=s.left-ox,right=s.right-ox,top=self.floor_level(s)-oy,ceiling=s.top-oy)
                for s in self.desktop.screens]

    def anchor(self):
        box=self.control_box()
        screen=self.desktop._screen_at(self.body.orb.x(),self.body.orb.y())
        w,h=round(118*self.scale),round(128*self.scale)
        foot=self.floor_level(screen)
        y=round(foot-GROUND*self.scale)
        gap=6
        aligned=max(screen.left,min(screen.right-w,round(box.left())))
        # Grounded next to the tile horizontally, even if the owner drags the
        # Bubble high. Left first, right if needed, below a high tile if safe.
        # The lower transparent canvas padding may extend past the floor.
        choices=(math.floor(box.left()-gap-w),math.ceil(box.right()+gap),aligned)
        ox,oy=self.desktop.origin
        for cx in choices:
            if (screen.left<=cx and cx+w<=screen.right and y>=screen.top
                    and not self.overlaps((cx,y,w,h),box)):
                return dict(x=cx-ox-MID+MID*self.scale,y=foot-oy-GROUND,
                    panel=dict(left=box.left()-ox,top=box.top()-oy,right=box.right()-ox,
                               bottom=box.bottom()-oy,width=box.width(),height=box.height()))
        return None

    @staticmethod
    def overlaps(g, box):
        x,y,w,h=g
        return x<box.right()+4 and x+w>box.left()-4 and y<box.bottom()+4 and y+h>box.top()-4

    def automatic_floor(self,x,y,box):
        """Collision recovery is not an owner drag: never park it midair."""
        ox,oy=self.desktop.origin
        cx,cy=ox+x+MID,oy+y+GROUND
        screen=self.desktop._screen_at(cx,cy)
        margin=MID*self.scale
        floor=self.floor_level(screen)
        for px in (cx,box.left()-margin-6,box.right()+margin+6):
            if not screen.left+margin<=px<=screen.right-margin:continue
            tx,ty=px-ox-MID,floor-oy-GROUND
            g=self.desktop.cat_window(tx,ty,True,self.scale)
            if not self.footprint(g,True).intersects(box.adjusted(-4,-4,4,4)):
                return tx,ty
        return None

    def footprint(self,g,out):
        x,y,w,h=g
        # The actual body viewport, not the padded transparent roaming canvas.
        return self.rect(x+(71*self.scale if out else 0),y+(80*self.scale if out else 0),
                         round(118*self.scale),round(128*self.scale))

    def constrain_tile_drag(self,dx,dy):
        if self.closed or self.last_body is None or self.view.opacity()==0:
            return dx,dy
        return blocked_delta(self.control_box(),self.last_body,dx,dy)

    def report(self, reason):
        if self.offscreen or reason==self.last_visibility_reason:
            return
        self.last_visibility_reason=reason
        # Bounded transition log; no words, coordinates or config.
        try:
            p=HERE/"preview-state.log"
            mode="w" if p.exists() and p.stat().st_size>=8192 else "a"
            with p.open(mode,encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S")+" "+reason+"\n")
        except OSError:
            pass

    def geom(self, g):
        if g != self.last_geom:
            if not (0 < g[2] <= 390 and 0 < g[3] <= 345):
                raise RuntimeError("Kitten escaped bounds")
            self.view.setGeometry(*g)
            self.last_geom = g
            if hasattr(self, "u"):
                self.verify_bounds()

    def guard_native(self):
        import ctypes
        from ctypes import wintypes
        u=ctypes.WinDLL("user32", use_last_error=True)
        for name in ("GetWindowLongPtrW","SetWindowLongPtrW"):
            fn=getattr(u,name)
            fn.argtypes=[wintypes.HWND,ctypes.c_int]+([ctypes.c_ssize_t] if name.startswith("Set") else [])
            fn.restype=ctypes.c_ssize_t
        u.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype=wintypes.BOOL
        u.GetAsyncKeyState.argtypes=[ctypes.c_int]; u.GetAsyncKeyState.restype=ctypes.c_short
        u.GetThreadDpiAwarenessContext.restype=ctypes.c_void_p
        u.GetAwarenessFromDpiAwarenessContext.argtypes=[ctypes.c_void_p]
        u.GetAwarenessFromDpiAwarenessContext.restype=ctypes.c_int
        if u.GetAwarenessFromDpiAwarenessContext(u.GetThreadDpiAwarenessContext()) != 2:
            raise RuntimeError("Per-monitor DPI awareness not verified")
        self.u,self.ct,self.wt,self.hwnd=u,ctypes,wintypes,int(self.view.winId())
        if not self.bits() & 0x80000:
            raise RuntimeError("Kitten surface is not layered")
        self.u.SetWindowLongPtrW(self.hwnd,-20,self.bits()|0x08000000)
        self.verify_bounds()

    def bits(self):
        return self.u.GetWindowLongPtrW(self.hwnd,-20)

    def verify_bounds(self):
        g=self.view.geometry()
        if not (0<g.width()<=390 and 0<g.height()<=345):
            raise RuntimeError("Exceeded logical renderer bounds")
        if self.offscreen:
            return
        r=self.wt.RECT()
        if not self.u.GetWindowRect(self.hwnd,self.ct.byref(r)):
            raise RuntimeError("Could not verify compositor bounds")
        w,h=r.right-r.left,r.bottom-r.top
        if not (0<w<=800 and 0<h<=720 and w*h<self.max_area):
            raise RuntimeError("Exceeded native renderer bounds")
        if self.bits() & 0x08080000 != 0x08080000:
            raise RuntimeError("Native compositor flags changed")

    def pass_through(self, value):
        if self.offscreen:
            return
        b=self.bits()
        if bool(b&0x20)!=value:
            self.u.SetWindowLongPtrW(self.hwnd,-20,(b|0x20) if value else (b&~0x20))
        if bool(self.bits()&0x20)!=value:
            raise RuntimeError("Kitten click-through verification failed")

    def snapshot(self):
        val=self.root.property("snapshot")
        return val.toVariant() if hasattr(val,"toVariant") else val

    def send(self, action, **data):
        self.root.send({"action":action, **data})

    def apply_appearance(self):
        if self.requested_appearance is None or self.pending_appearance is not None or not self.initialized or self.drag:
            return
        if time.monotonic()<self.appearance_retry_at:return
        self.appearance_retry_at=time.monotonic()+.25
        d=self.snapshot()
        if d.get("mode") not in ("home","rest") or self.body.view.get("kind") in ("ask","phrase","need"):
            return
        coat,scale=self.requested_appearance
        old=self.scale;self.scale=scale
        try:
            home=self.anchor()
            if home is None:return
            position=None
            if d.get("mode")=="rest":
                ox,oy=self.desktop.origin
                cx,cy=d["footX"]+ox,d["footY"]+oy
                screen=self.desktop._screen_at(cx,cy)
                was_floor=screen.bottom-math.ceil(4*old)
                cx=max(screen.left+MID*scale,min(screen.right-MID*scale,cx))
                cy=max(screen.top+GROUND*scale,min(self.floor_level(screen),cy))
                if abs(d["footY"]+oy-was_floor)<2:cy=self.floor_level(screen)
                position=dict(x=cx-ox-MID,y=cy-oy-GROUND)
                g=self.desktop.cat_window(position["x"],position["y"],True,scale)
                if self.footprint(g,True).intersects(self.control_box().adjusted(-4,-4,4,4)):
                    self.report("appearance:deferred_clearance")
                    return
            self.requested_appearance=None
            self.appearance_revision+=1
            self.pending_appearance=(coat,scale,home)
            self.send("appearance",revision=self.appearance_revision,coat=coat,scale=scale,
                      anchor=home,position=position,floors=self.floors())
        finally:self.scale=old

    def handle(self,message):
        if type(message) is dict and set(message)=={"kitten_appearance"}:
            payload=message["kitten_appearance"]
            if type(payload) is dict and set(payload)=={"kitten_scale","kitten_coat"}:
                try:self.requested_appearance=appearance(payload)
                except ValueError:return
                self.defer_idle()
                self.appearance_retry_at=0.
                self.timer.setInterval(ACTIVE_TICK_MS)
            return
        # The existing private Bubble stdio channel carries only exact visual
        # intents; it cannot start audio, approve a question or run commands.
        if type(message) is dict and set(message)=={"kitten_action"}:
            name=message["kitten_action"]
            if type(name) is str and name in VISUAL_ACTIONS:
                self.action(name)

    def action(self,name):
        if self.closed:
            return
        if name=="close":
            self.close("owner_close")
            return
        if not self.initialized:
            return
        self.defer_idle()
        self.timer.setInterval(ACTIVE_TICK_MS)
        if name=="double-click":
            # A visual wake never changes call or microphone state.
            d=self.snapshot()
            if d.get("pose") in ("sleep","doze","peek"):
                self.send("wake")
                self.report("command:visual_wake")
                return
            name="stroll"
        if name == "recall":
            home=self.anchor()
            if home is not None:
                self.await_park=False
                self.recalling=time.monotonic()+20
                self.send("tile",keepDocked=True,**home)
                self.send("recall")
        elif name == "stroll":
            self.recalling=0.
            box=self.control_box()
            ox,oy=self.desktop.origin
            self.stroll_pending=(self.snapshot().get("footX",0),time.monotonic(),False)
            self.send("manual-stroll",panel=dict(left=box.left()-ox,right=box.right()-ox,
                      top=box.top()-oy,bottom=box.bottom()-oy,width=box.width(),height=box.height()))
        elif name == "idle":
            self.recalling=0.
            self.drag=None
            self.send("idle")
        if name in VISUAL_ACTIONS:
            self.report("command:"+name)

    def drag_start(self):
        if self.initialized:
            self.defer_idle()
            self.timer.setInterval(ACTIVE_TICK_MS)
            self.recalling=0.
            d=self.snapshot(); p=self.cursor.pos()
            if d.get("wakeCycle"):
                self.send("cancel-wake")
            x,y=self.last_world or (d["x"],d["y"])
            self.drag=(p.x(),p.y(),x,y,False)

    def drag_end(self):
        if self.drag and self.drag[-1]:
            self.send("drop")
        self.drag=None

    def tick(self):
        if self.closed:
            return
        try:
            # Explicit companion session stays up; preview sessions stay timed.
            if not self.offscreen:
                if self.limit is not None and time.monotonic()-self.started>=self.limit:
                    self.close("timeout"); return
            self.root.setProperty("nowMs",(time.monotonic()-self.started)*1000)
            self.root.wake()
            if self.root.property("fault"):
                raise RuntimeError(self.root.property("fault"))
            if not self.root.property("reportedReady"):
                return
            if self.pending_appearance is not None and self.snapshot().get("appearance",{}).get("revision")==self.appearance_revision:
                self.coat,self.scale,self.last_anchor=self.pending_appearance
                self.pending_appearance=None
                self.last_body=None
            if self.display_due is not None:
                self.recover_display();return
            if self.display_waiting:
                if self.snapshot().get("displayRevision")!=self.display_revision:return
                self.verify_bounds();self.display_waiting=False
            self.apply_appearance()
            home=self.anchor()
            orb=(round(self.body.orb.x()),round(self.body.orb.y()))
            kind=self.body.view.get("kind","idle")
            orb_moved=self.last_orb is not None and orb!=self.last_orb
            if not self.initialized:
                if home is None:
                    self.report("hidden:no_clearance")
                    return
                self.send("world",floors=self.floors())
                self.send("tile",initial=True,**home)
                self.send("appearance",revision=1,coat=self.coat,scale=self.scale,anchor=home)
                self.initialized=True
            elif home is not None and (home != self.last_anchor or orb_moved):
                self.send("tile",keepDocked=not orb_moved,**home)
            elif home is None and orb_moved and self.last_anchor is not None:
                self.send("tile",keepDocked=False,**self.last_anchor)
            if home is not None:
                self.last_anchor=home
            self.last_orb=orb
            state=visual_state(kind)
            if hasattr(self.body,"mic_on") and hasattr(self.body,"audio_enabled"):
                state["mic"]=bool(self.body.audio_enabled and self.body.mic_on)
                if state["mic"] or (self.body.audio_enabled and getattr(self.body,"call_started",None) is not None):
                    state["phase"]="live"
            state_changed=state != self.last_state
            if state_changed:
                self.send("state",**state)
                self.last_state=state
            d=self.snapshot()
            docked=d.get("mode")=="home"
            if orb_moved and docked:
                self.await_park=True
            elif not docked:
                self.await_park=False
            # Compensate for asynchronous canvas updates only while docked;
            # never pull the cat along with a moved tile or active drag.
            wx,wy=d["x"],d["y"]
            if docked and home is not None and not self.await_park and not self.drag:
                wx,wy=home["x"],home["y"]
                self.recalling=0.
            s=self.control_box()
            g=self.desktop.cat_window(wx,wy,d["out"],self.scale)
            visual=self.footprint(g,d["out"])
            # Explicit Recall is the original jump-to-dock animation. Its
            # brief passage by the tile is protected by click-through below.
            if not docked and time.monotonic()>=self.recalling and self.last_body is not None:
                dx,dy=visual.x()-self.last_body.x(),visual.y()-self.last_body.y()
                mx,my=blocked_delta(self.last_body,s,dx,dy)
                if abs(mx-dx)>.1 or abs(my-dy)>.1:
                    wx+=mx-dx;wy+=my-dy
                    if not self.drag:
                        floor=self.automatic_floor(wx,wy,s)
                        if floor is not None:wx,wy=floor
                    self.send("drag",x=wx,y=wy,automatic=not bool(self.drag))
                    if not self.drag:self.send("drop",automatic=True)
                    g=self.desktop.cat_window(wx,wy,d["out"],self.scale)
                    visual=self.footprint(g,d["out"])
            x,y,w,h=g
            control_overlap=self.overlaps(g,s)
            body_overlap=visual.intersects(s)
            # If tile morphs across a parked cat (rather than a blocked drag),
            # keep the cat visible and existing call controls above/clickable.
            raise_controls=control_overlap and not self.was_overlap
            self.was_overlap=control_overlap
            menu=getattr(self.body,"menu",None)
            reason=("hidden:approval" if kind in ("ask","phrase","need") else
                    "hidden:menu" if menu and menu.isVisible() else
                    "visible:overlap" if body_overlap else "visible")
            safe=reason.startswith("visible")
            if not safe or control_overlap:
                self.pass_through(True)
            self.geom(g)
            if self.stroll_pending is not None:
                origin,started,moving=self.stroll_pending
                displacement=abs(d.get("footX",origin)-origin)
                active=d.get("manualStroll",False)
                if active and not moving and displacement>6:
                    self.report("stroll:moving")
                    self.stroll_pending=(origin,started,True)
                elif not active and (moving or time.monotonic()-started>2):
                    self.report("stroll:stopped_after_movement" if displacement>=30 else "stroll:blocked_or_interrupted")
                    self.stroll_pending=None
            if raise_controls and hasattr(self.body,"on_top"):
                self.body.on_top()
            self.last_world=(wx,wy)
            self.last_body=visual
            opacity=1 if safe else 0
            if self.view.opacity()!=opacity:
                self.view.setOpacity(opacity)
            self.report(reason)
            p=self.cursor.pos(); px,py=p.x(),p.y()
            body_x=px-x-(71*self.scale if d["out"] else 0)
            body_y=py-y-(80*self.scale if d["out"] else 0)
            on_work=any(q.left<=px<q.right and q.top<=py<q.bottom for q in self.desktop.screens)
            near=(on_work and -18*self.scale<body_x<118*self.scale and 12*self.scale<body_y<118*self.scale)
            # Padded transparent overlap isn't a solid obstacle. Permit grabbing
            # the visible cat there, but give real controls and active tile drag
            # priority, with the original Bubble topmost during the overlap.
            over_controls=(s.left()-4<=px<=s.right()+4 and s.top()-4<=py<=s.bottom()+4)
            self.pass_through(not safe or not on_work or (control_overlap and over_controls)
                              or bool(getattr(self.body,"grip",None)) or (not near and not self.drag))
            if not safe:
                if self.drag:self.drag_end()
            elif self.drag:
                fx,fy,ax,ay,moved=self.drag
                if not self.offscreen and not self.u.GetAsyncKeyState(1)&0x8000:
                    self.drag_end()
                else:
                    dx,dy=px-fx,py-fy
                    if moved or abs(dx)+abs(dy)>5:
                        self.drag=fx,fy,ax,ay,True
                        ox,oy=self.desktop.origin
                        # Restrict visible contact point to the nearest work area,
                        # not a desktop-sized rectangular transparent window.
                        scr=self.desktop._screen_at(px,py)
                        cx=max(scr.left+MID*self.scale,min(scr.right-MID*self.scale,ox+ax+dx+MID))
                        cy=max(scr.top+GROUND*self.scale,min(self.floor_level(scr),oy+ay+dy+GROUND))
                        tx,ty=cx-ox-MID,cy-oy-GROUND
                        mx,my=blocked_delta(self.last_body,s,tx-wx,ty-wy)
                        self.send("drag",x=wx+mx,y=wy+my)
            elif (px,py)!=self.last_cursor:
                ox,oy=self.desktop.origin
                mx=d["x"]+MID+(px-ox-d["x"]-MID)/self.scale
                my=d["y"]+GROUND+(py-oy-d["y"]-GROUND)/self.scale
                self.send("pointer",x=mx,y=my)
            owner_activity=near and (px,py)!=self.last_cursor
            self.last_cursor=(px,py)
            # Quiet, settled sleep already uses the original reduced cadence.
            # Poll less often only while truly idle; no loss of real mic/drag/
            # command state. Resume the active rate around the cat or moving UI.
            goal=getattr(self.body,"goal",None)
            morphing=goal is not None and any(abs(a-b)>.5 for a,b in zip(goal.getRect(),self.body.shape.getRect()))
            sleepy=(safe and kind in ("idle","muted","stopped") and not state_changed
                    and not state["mic"] and not d.get("mic")
                    and d.get("pose")=="sleep" and d.get("doing")=="sleep"
                    and d.get("mode") in ("home","rest") and not self.drag
                    and not getattr(self.body,"grip",None) and not morphing and not near)
            focus=getattr(self.body,"focus_state",None) or {}
            focus_quiet=bool(focus.get("active") or focus.get("notice"))
            if self.idle_enabled and focus_quiet and not self.focus_quiet and d.get("visualWake") and not state["mic"] and state["phase"]!="live":
                self.send("idle-cancel")
            self.focus_quiet=focus_quiet
            clear=(safe and not body_overlap and not near and not orb_moved and not morphing
                   and kind in ("idle","muted","stopped") and not state["mic"] and state["phase"]!="live"
                   and not getattr(self.body,"grip",None) and not self.drag and not focus.get("active") and not focus.get("notice"))
            self.idle_activity(d,clear=clear,quiet=sleepy and not d.get("roll") and not d.get("stroking"),owner_activity=owner_activity)
            cadence=SLEEP_TICK_MS if sleepy else ACTIVE_TICK_MS
            if self.timer.interval()!=cadence:
                self.timer.setInterval(cadence)
        except Exception as exc:
            self.error=str(exc)
            self.close("fault:"+type(exc).__name__)

    def close(self,reason="app_exit",*_):
        if self.closed:
            return
        self.closed=True
        if getattr(self.body,"kitten_drag_constraint",None)==self.constrain_tile_drag:
            self.body.kitten_drag_constraint=None
        self.report("closed:"+reason)
        self.timer.stop()
        self.view.hide()
        self.view.close()

def attach(app,body):
    """Default untouched legacy Bubble. This opt-in remains owner-test only."""
    from settings import load
    cfg=load()
    if not allowed(cfg,os.environ):
        return None
    # Qt Quick uses the same software-rendered backend as the measured prototype.
    os.environ["QT_QUICK_BACKEND"]="software"
    try:
        pet=Pet.__new__(Pet)
        pet.__init__(app,body,cfg)
        return pet
    except Exception as exc:
        if "pet" in locals() and hasattr(pet,"view") and hasattr(pet,"timer"):
            pet.close("startup:"+type(exc).__name__)
        print("Kitten preview disabled:",exc,file=sys.stderr,flush=True)
        return None

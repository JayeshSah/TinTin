"""Bounds for separate kitten/tile surfaces in a common desktop coordinate system."""
from dataclasses import dataclass
from math import ceil, isfinite

MID, GROUND = 59, 113
ROAM_X, ROAM_Y = 71, 80
CAT_W, CAT_H, ROAM_W, ROAM_H = 118, 128, 260, 230
TILE_W, TILE_H, TILE_GAP, TILE_Y = 178, 102, 122, 12

@dataclass(frozen=True)
class Screen:
    left: int
    top: int
    right: int
    bottom: int

    def __post_init__(self):
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("Invalid work area")

@dataclass(frozen=True)
class Desktop:
    screens: tuple[Screen, ...]

    @property
    def origin(self):
        return min(s.left for s in self.screens), min(s.top for s in self.screens)

    @property
    def world_size(self):
        x,y=self.origin
        return max(s.right for s in self.screens)-x,max(s.bottom for s in self.screens)-y

    @property
    def floors(self):
        x,y=self.origin
        return [{"left":s.left-x,"right":s.right-x,"top":s.bottom-y} for s in self.screens]

    def _screen_at(self,x,y):
        def dist(s):
            dx=max(s.left-x,0,x-s.right);dy=max(s.top-y,0,y-s.bottom)
            return dx*dx+dy*dy
        return min(self.screens,key=dist)

    def home(self,x,y,scale):
        """Clamp only the tile when it moves, leaving room for the original cat-left arrangement."""
        self._scale(scale)
        s=self._screen_at(x+TILE_W/2,y+TILE_H/2)
        lo_x,hi_x=s.left+ceil(TILE_GAP*scale),s.right-TILE_W
        lo_y,hi_y=s.top+ceil(TILE_Y*scale),s.bottom-max(TILE_H,ceil((CAT_H-TILE_Y)*scale))
        if lo_x>hi_x or lo_y>hi_y:
            raise ValueError("Monitor cannot fit the bounded pair")
        px=max(lo_x,min(hi_x,x));py=max(lo_y,min(hi_y,y))
        return self.anchor(px,py,scale)

    def anchor(self,px,py,scale):
        """Recompute kitten home without moving an already positioned tile."""
        self._scale(scale)
        ox,oy=self.origin
        panel={"left":px-ox,"top":py-oy,"right":px-ox+TILE_W,"bottom":py-oy+TILE_H,
            "width":TILE_W,"height":TILE_H}
        return {"x":panel["left"]-(TILE_GAP-MID)*scale-MID,
                "y":panel["top"]+(GROUND-TILE_Y)*scale-GROUND,"panel":panel}

    def cat_window(self,x,y,out,scale):
        """Keep floor/contact point fixed at every size and ignore transparent roam padding."""
        self._scale(scale)
        ox,oy=self.origin
        w,h=(ROAM_W,ROAM_H) if out else (CAT_W,CAT_H)
        rx,ry=(ROAM_X,ROAM_Y) if out else (0,0)
        return (round(ox+x+MID-(MID+rx)*scale),round(oy+y+GROUND-(GROUND+ry)*scale),
                round(w*scale),round(h*scale))

    @staticmethod
    def _scale(scale):
        if type(scale) not in (int,float) or not isfinite(scale) or not .5<=scale<=2.5:
            raise ValueError("Invalid scale")

def self_test():
    d=Desktop((Screen(-1660,-100,0,760),Screen(0,0,1780,630)))
    assert d.world_size==(3440,860)
    assert d.floors[0]["top"]==860 and d.floors[1]["top"]==730
    for scale in (.5,1.5,1.75,2.5):
        h=d.home(-100,300,scale);t=h["panel"];x,y,w,ht=d.cat_window(h["x"],h["y"],False,scale)
        assert abs((t["left"]+d.origin[0])-(x+w)-4*scale)<=1
        assert t["left"]+d.origin[0]<=-178
        rx,ry,rw,rh=d.cat_window(1500,747,True,scale)
        assert abs(ry+(GROUND+ROAM_Y)*scale-760)<=.5
        assert (rw,rh)==(round(260*scale),round(230*scale))
        h=d.home(400,295,scale)
        t=h["panel"]
        assert t["left"]+d.origin[0]>=0

if __name__=="__main__":
    self_test()
    print("negative-origin, uneven monitor floors, left home, scale and roam padding: PASS")


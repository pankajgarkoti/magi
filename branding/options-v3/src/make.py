"""mAGI v3: the bus option's blocky monoline lettering + the tittle idea (an m with a dot centred above it).

Everything is built from rectangles and quarter-round corners on a grid of T (stem) units:
cap height 7T, x-height 5T, dot 1T, gap 1T (so the dot's top sits on the cap line), m counters 2T.
No fonts: outlines only.

usage: make.py <variant>     variants: node | block | block-heavy
"""
import sys, pathlib
import shapes as S
from common import *

K = 0.5522847498

def rrect(x, y, w, h, tl=0, tr=0, br=0, bl=0):
    """filled rect, per-corner radii, y down."""
    p = S.pathops.Path(); pen = p.getPen()
    pen.moveTo((x + tl, y))
    pen.lineTo((x + w - tr, y))
    if tr: pen.curveTo((x + w - tr + K*tr, y), (x + w, y + tr - K*tr), (x + w, y + tr))
    pen.lineTo((x + w, y + h - br))
    if br: pen.curveTo((x + w, y + h - br + K*br), (x + w - br + K*br, y + h), (x + w - br, y + h))
    pen.lineTo((x + bl, y + h))
    if bl: pen.curveTo((x + bl - K*bl, y + h), (x, y + h - bl + K*bl), (x, y + h - bl))
    pen.lineTo((x, y + tl))
    if tl: pen.curveTo((x, y + tl - K*tl), (x + tl - K*tl, y), (x + tl, y))
    pen.closePath(); return p


class Face:
    def __init__(s, T, R, ri, XH=None, H=None, C=None, D=None, gap=None, U=None):
        # U = grid unit for proportions (defaults to T); T = stem. Heavier variants raise T at fixed U.
        U = U or T; s.U = U
        s.T, s.R, s.ri = T, R, ri
        s.XH = XH if XH is not None else 5*U
        s.H = H if H is not None else 7*U
        s.C = C if C is not None else (7*U - 3*T)/2
        s.D = D if D is not None else T
        s.gap = gap if gap is not None else s.H - s.XH - s.D

    def m(s, x=0, y=0):
        T, C, XH, R, ri = s.T, s.C, s.XH, s.R, s.ri
        W = 3*T + 2*C
        p = rrect(x, y - XH, W, XH, R, R, 0, 0)
        for i in range(2):
            p = S.diff(p, rrect(x + T + i*(T + C), y - XH + T, C, XH, ri, ri, 0, 0))
        return p, W

    def dot(s, cx, y, shape):
        """dot centred on cx; square dot's bottom sits one gap above the x-height. Round dot has the same centre and
        ~1.15x the width so it carries the same visual mass as the square."""
        D = s.D; cy = y - s.XH - s.gap - D/2
        if shape == "square": return S.rect(cx - D/2, cy - D/2, D, D)
        return S.circle(cx, cy, D*0.58)

    def A(s, x=0, y=0):
        T, H, R, ri = s.T, s.H, s.R, s.ri; W = 5.5*s.U
        bar_top = y - 0.40*H  # crossbar
        p = rrect(x, y - H, W, H, R, R, 0, 0)
        p = S.diff(p, rrect(x + T, y - H + T, W - 2*T, bar_top - (y - H + T), ri, ri, 0, 0))
        p = S.diff(p, S.rect(x + T, bar_top + T, W - 2*T, y - bar_top))
        return p, W

    def G(s, x=0, y=0):
        T, H, R, ri = s.T, s.H, s.R, s.ri; W = 5.5*s.U
        p = S.diff(rrect(x, y - H, W, H, R, R, R, R), rrect(x + T, y - H + T, W - 2*T, H - 2*T, ri, ri, ri, ri))
        bar_top = y - 0.47*H
        p = S.diff(p, S.rect(x + W - T - 1, y - H + max(R, T) + 0.75*T, T + 2, bar_top - (y - H + max(R, T) + 0.75*T)))
        p = S.union([p, S.rect(x + W - 2.75*s.U, bar_top, 2.75*s.U, T)])
        return p, W

    def I(s, x=0, y=0):
        T, H = s.T, s.H; W = 3.75*s.U
        cx = x + W/2
        p = S.union([S.rect(cx - T/2, y - H, T, H), S.rect(x, y - H, W, T), S.rect(x, y - T, W, T)])
        return p, W


VARIANTS = {
    # name: stem T, outer radius R, inner radius ri, dot shape, mark colours (m, dot) -> resolved per theme
    "node":        dict(T=8, R=12, ri=4, dot="round",  title="mAGI · node",
                        desc="bus lettering; the m's dot is the bus's red node, centred over the middle stem. Orange m, red dot."),
    "block":       dict(T=8, R=12, ri=4, dot="square", title="mAGI · block",
                        desc="bus lettering; the dot is a square orange block one stem wide, one stem above the m. Ink m, orange dot."),
    "block-heavy": dict(T=10, U=8, R=13, ri=3, dot="square", title="mAGI · block heavy",
                        desc="as block, stems 25% heavier (same proportions, tighter counters and shoulders): holds up better at small sizes."),
}

name = sys.argv[1]
V = VARIANTS[name]
F = Face(V["T"], V["R"], V["ri"], U=V.get("U"))
OUT = OUT_ROOT / name
TMP = pathlib.Path(__file__).resolve().parent / "tmp" / name; TMP.mkdir(parents=True, exist_ok=True)

def accent():
    return RED if V["dot"] == "round" else ORANGE

# ---- glyph assembly
def mark_parts(f=F):
    m, W = f.m(0, 0); d = f.dot(W/2, 0, V["dot"]); return m, d

# spacing between letters, in T: after m, after A, after G
SP = {"m": 1.3, "A": 1.05, "G": 0.95}
def word_parts():
    x = 0; out = {}
    m, W = F.m(x); out["m"] = m; out["dot"] = F.dot(x + W/2, 0, V["dot"]); x += W + SP["m"]*F.U
    a, W = F.A(x); out["A"] = a; x += W + SP["A"]*F.U
    g, W = F.G(x); out["G"] = g; x += W + SP["G"]*F.U
    i, W = F.I(x); out["I"] = i
    return out

wp = word_parts()
mk_m, mk_dot = mark_parts()

def word_items(theme, colour):
    fg = INK_DARK_FG if theme == "dark" else INK_LIGHT_FG
    if not colour: return [(S.union([wp[k] for k in ("m", "dot", "A", "G", "I")]), fg)]
    return [(wp["m"], fg), (wp["dot"], accent()), (S.union([wp["A"], wp["G"], wp["I"]]), ORANGE)]

def mark_items(theme, colour, f_m=None, f_dot=None):
    m = f_m or mk_m; d = f_dot or mk_dot
    fg = INK_DARK_FG if theme == "dark" else INK_LIGHT_FG
    if not colour: return [(S.union([m, d]), fg)]
    if V["dot"] == "round": return [(m, ORANGE), (d, RED)]          # bus mark: orange taps, red node
    return [(m, fg), (d, ORANGE)]

for theme in ("dark", "light"):
    for col, cn in ((True, "colour"), (False, "mono")):
        write(OUT / f"wordmark-{cn}-on-{theme}.svg", paths_svg(word_items(theme, col), 6))
        write(OUT / f"mark-{cn}-on-{theme}.svg", paths_svg(mark_items(theme, col), 6))
        tile = "#1A1A20" if theme == "dark" else "#111114"
        # on light the tile is dark, so the mark inside is drawn in dark-theme colours
        write(OUT / f"lockup-{cn}-on-{theme}.svg",
              lockup_svg(word_items(theme, col), mark_items("dark", col), tile_bg=tile, mark_fill=0.62))

# ---- favicons
def fav_tile(theme, size):
    return ("#111114", INK_DARK_FG) if theme == "dark" else (INK_LIGHT_BG, INK_LIGHT_FG)

def pixel_fav(theme, size):
    """16 and 32 are drawn on the pixel grid directly (integer stems, counters and dot)."""
    bg, fg = fav_tile(theme, size); extra = ""
    if size == 32:
        f = Face(T=4, R=4.5, ri=1, XH=13, C=4, D=4, gap=3); x0, base, rx = 6, 26, 7
    else:
        f = Face(T=2, R=1.5, ri=0, XH=6, C=2, D=2, gap=2); x0, base, rx = 3, 13, 3.5
    m, W = f.m(x0, base)
    cx = x0 + W/2
    if V["dot"] == "round":
        # pixel-round: a D x D block with its corner pixels knocked out (32), plain 2x2 at 16 (colour carries it)
        d = f.dot(cx, base, "square")
        if size == 32:
            b = d.bounds
            corners = [(b[0], b[1]), (b[2]-1, b[1]), (b[0], b[3]-1), (b[2]-1, b[3]-1)]
            for (qx, qy) in corners: d = S.diff(d, S.rect(qx, qy, 1, 1))
            extra = "".join(f'<rect x="{qx:g}" y="{qy:g}" width="1" height="1" fill="{RED}" fill-opacity="0.45"/>' for qx, qy in corners)
    else:
        d = f.dot(cx, base, "square")
    if V["dot"] == "round": cm, cd = ORANGE, RED
    else: cm, cd = fg, ORANGE
    if V["T"] > 8 and size == 32:  # heavy: 5px stems, 3px counters
        f = Face(T=5, R=5, ri=1, XH=13, C=3, D=5, gap=2); m, W = f.m(5, base); d = f.dot(5 + W/2, base, "square")
    if V["T"] > 8 and size == 16:
        f = Face(T=2, R=1.5, ri=0, XH=7, C=2, D=2, gap=1); m, W = f.m(3, 13); d = f.dot(3 + W/2, 13, "square")
    body = f'<rect width="{size}" height="{size}" rx="{rx}" fill="{bg}"/><path fill="{cm}" d="{S.d(m)}"/><path fill="{cd}" d="{S.d(d)}"/>{extra}'
    return svg_doc(size, size, body)

fav = {}
for theme in ("dark", "light"):
    bg, fg = fav_tile(theme, 512)
    mi = mark_items(theme, True)
    big = tile_svg(mi, 512, bg, inset=0.17)
    write(OUT / f"favicon-{theme}.svg", big); fav[theme] = {}
    for sz in (16, 32, 180, 512):
        pth = OUT / f"favicon-{theme}-{sz}.png"
        if sz in (16, 32):
            s = pixel_fav(theme, sz); write(OUT / f"favicon-{theme}-{sz}.svg", s); raster_exact(s, pth, sz)
        else:
            raster_exact(big, pth, sz)
        fav[theme][sz] = pth

preview(name, V["title"], V["desc"],
        OUT / "lockup-colour-on-dark.svg", OUT / "lockup-colour-on-light.svg",
        OUT / "mark-colour-on-dark.svg", OUT / "mark-colour-on-light.svg",
        fav["dark"], fav["light"], OUT_ROOT / f"{name}-preview.png", TMP)
print("done", name)

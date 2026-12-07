#!/usr/bin/env python3
"""Generate the three mAGI logo options (SVG) and their PNG previews.
Every shape is a path; no fonts are needed, so the SVGs render the same everywhere.
  python3 branding/options/make.py      (PNG previews need google-chrome or chromium, headless)"""
import pathlib, shutil, subprocess, tempfile

OUT = pathlib.Path(__file__).resolve().parent
SW = 7  # wordmark stroke

# Wordmark "mAGI", monoline, built from strokes. Lower-case m on the x-height (y 18..56),
# capitals A G I on the cap height (y 0..56). Rounded shoulders echo each other.
WORD = [
    (0,   "M2 56 V30 Q2 18 13 18 Q24 18 24 30 V56 M24 30 Q24 18 35 18 Q46 18 46 30 V56"),   # m
    (60,  "M2 56 V14 Q2 2 14 2 H24 Q36 2 36 14 V56 M2 33 H36"),                              # A
    (110, "M36 14 Q36 2 24 2 H14 Q2 2 2 14 V44 Q2 56 14 56 H24 Q36 56 36 44 V31 H21"),        # G
    (160, "M19 2 V56 M7 2 H31 M7 56 H31"),                                                   # I
]
WORD_W, WORD_H = 196, 58


def wordmark(color, accent=None, x=0, y=0, scale=1.0):
    g = [f'<g transform="translate({x} {y}) scale({scale})" fill="none" stroke-width="{SW}" '
         f'stroke-linecap="square" stroke-linejoin="miter">']
    for i, (dx, d) in enumerate(WORD):
        c = color if (i == 0 or accent is None) else accent  # colour variant: m in one colour, AGI in the other
        g.append(f'<path transform="translate({dx} 0)" stroke="{c}" d="{d}"/>')
    g.append("</g>")
    return "".join(g)


# ---- three marks, each on a 32x32 grid so they hold at favicon size
def mark_bus(c1, c2, bg=None):
    """One conversation feeding many agents: a large node on a bus line, three agents on taps."""
    return (f'{f"<rect width=32 height=32 rx=6 fill={bg!r}/>" if bg else ""}'
            f'<path d="M10 10 H29 M15.5 10 V20 M21.5 10 V20 M27.5 10 V20" stroke="{c1}" stroke-width="3" fill="none"/>'
            f'<circle cx="7.5" cy="10" r="5" fill="{c2}"/>'
            f'<rect x="13" y="21" width="5" height="5" fill="{c1}"/><rect x="19" y="21" width="5" height="5" fill="{c1}"/>'
            f'<rect x="25" y="21" width="5" height="5" fill="{c1}"/>')


def mark_grid(c1, c2, bg=None):
    """A tmux layout: the conversation pane on the left (prompt), three agent panes on the right."""
    return (f'{f"<rect width=32 height=32 rx=6 fill={bg!r}/>" if bg else ""}'
            f'<rect x="3" y="4" width="26" height="24" rx="2" fill="none" stroke="{c1}" stroke-width="2.5"/>'
            f'<path d="M18 4 V28 M18 12 H29 M18 20 H29" stroke="{c1}" stroke-width="2.5" fill="none"/>'
            f'<path d="M7 12 L11 16 L7 20" stroke="{c2}" stroke-width="2.5" fill="none" stroke-linecap="square"/>'
            f'<path d="M12 21.5 H15" stroke="{c2}" stroke-width="2.5"/>')


BUBBLE = "M5 3 H27 Q30 3 30 6 V21 Q30 24 27 24 H13 L6 30 V24 H5 Q2 24 2 21 V6 Q2 3 5 3 Z"
# inside: one wide pane (the conversation) over three small ones (the agents)
PANES = "M7 7.5 H25 V12 H7 Z M7 15 H12 V19.5 H7 Z M13.5 15 H18.5 V19.5 H13.5 Z M20 15 H25 V19.5 H20 Z"


def mark_bubble(c1, c2, bg=None):
    """One conversation holding many windows: a speech bubble with a tmux-style split inside."""
    if c1 == c2:  # mono: the panes are cut out of the bubble (even-odd), so any background shows through
        return f'<path fill-rule="evenodd" fill="{c1}" d="{BUBBLE} {PANES}"/>'
    return (f'{f"<rect width=32 height=32 rx=6 fill={bg!r}/>" if bg else ""}'
            f'<path d="{BUBBLE}" fill="{c1}"/><path d="{PANES}" fill="{c2}"/>')


OPTIONS = {
    "a-bus": dict(mark=mark_bus, c1="#ff8c1a", c2="#e5322d", word=("#e6e6ea", "#ff8c1a"), bg="#0b0b0f",
                  note="Bus line: one large node (the conversation) on a line, three agents on taps. NERV palette."),
    "b-grid": dict(mark=mark_grid, c1="#9be564", c2="#9d6ff0", word=("#9d6ff0", "#ece6f7"), bg="#0d0a14",
                   note="tmux grid: a prompt pane on the left, three agent panes on the right. Unit-01 palette."),
    "c-bubble": dict(mark=mark_bubble, c1="#8aadf4", c2="#24273a", word=("#c6a0f6", "#cad3f5"), bg="#24273a",
                     note="Speech bubble with a tmux-style split inside: one wide pane over three small ones. Blue palette."),
}


def svg(w, h, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
            f'<title>{title}</title>{body}</svg>\n')


def build():
    files = []
    for name, o in OPTIONS.items():
        d = OUT / name
        d.mkdir(exist_ok=True)
        m = o["mark"]
        variants = {
            "mark-colour.svg": svg(32, 32, m(o["c1"], o["c2"]), "mAGI"),
            "mark-colour-tile.svg": svg(32, 32, m(o["c1"], o["c2"], bg=o["bg"]), "mAGI"),
            # mono: one ink colour (currentColor), so it follows the surrounding text colour
            "mark-mono.svg": svg(32, 32, m("currentColor", "currentColor"), "mAGI"),
        }
        H = 58
        lw = 32 * H / 32 + 18 + WORD_W
        mark_g = lambda body: f'<g transform="scale({H/32})">{body}</g>'
        variants["logo-colour.svg"] = svg(lw, H, mark_g(m(o["c1"], o["c2"])) + wordmark(o["word"][0], o["word"][1], x=H + 18, y=0), "mAGI")
        variants["logo-mono.svg"] = svg(lw, H, mark_g(variants["mark-mono.svg"].split("</title>", 1)[1].rsplit("</svg>", 1)[0])
                                        + wordmark("currentColor", x=H + 18), "mAGI")
        variants["wordmark-mono.svg"] = svg(WORD_W, WORD_H, wordmark("currentColor"), "mAGI")
        for fn, s in variants.items():
            (d / fn).write_text(s)
            files.append(d / fn)
        (d / "README.txt").write_text(o["note"] + "\n")
    return files


def previews():
    chrome = shutil.which("chromium-browser") or shutil.which("chromium") or shutil.which("google-chrome")
    if not chrome:
        print("no chromium: skipped PNG previews")
        return
    for name, o in OPTIONS.items():
        d = OUT / name
        inline = lambda f, color="": (d / f).read_text().replace("<svg ", f'<svg style="color:{color}" ', 1) if color else (d / f).read_text()
        sized = lambda f, px, color="": inline(f, color).replace('width="32" height="32"', f'width="{px}" height="{px}"', 1)
        html = f"""<html><body style="margin:0;font:14px monospace;background:#fff">
<div style="display:grid;grid-template-columns:1fr 1fr;width:1200px">
<div style="background:{o['bg']};padding:40px;height:340px">
  <div style="transform:scale(1.6);transform-origin:0 0">{inline('logo-colour.svg')}</div>
  <div style="margin-top:90px;display:flex;gap:28px;align-items:end">{sized('mark-colour.svg',128)}{sized('mark-colour.svg',64)}{sized('mark-colour.svg',32)}{sized('mark-colour.svg',16)}</div>
</div>
<div style="background:#f4f4f2;padding:40px;height:340px">
  <div style="transform:scale(1.6);transform-origin:0 0">{inline('logo-mono.svg', '#111')}</div>
  <div style="margin-top:90px;display:flex;gap:28px;align-items:end">{sized('mark-mono.svg',128,'#111')}{sized('mark-mono.svg',64,'#111')}{sized('mark-mono.svg',32,'#111')}{sized('mark-mono.svg',16,'#111')}{sized('mark-colour-tile.svg',64)}{sized('mark-colour-tile.svg',32)}{sized('mark-colour-tile.svg',16)}</div>
</div></div>
<div style="background:#000;color:#fff;padding:22px 40px;width:1120px;display:flex;gap:40px;align-items:center">
{inline('logo-mono.svg','#fff')}<span style="opacity:.6">{name}: {o['note']}</span></div>
</body></html>"""
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t) / "p.html"
            p.write_text(html)
            subprocess.run([chrome, "--headless=new", "--disable-gpu", f"--user-data-dir={t}/prof", "--hide-scrollbars",
                            f"--screenshot={OUT / (name + '-preview.png')}", "--window-size=1200,522", p.as_uri()],
                           capture_output=True, timeout=60)
        # favicon-size PNGs straight from the tile SVG
        for px in (16, 32, 180, 512):
            with tempfile.TemporaryDirectory() as t:
                p = pathlib.Path(t) / "f.html"
                p.write_text(f'<html><body style="margin:0;background:transparent">{sized("mark-colour-tile.svg", px)}</body></html>')
                subprocess.run([chrome, "--headless=new", "--disable-gpu", f"--user-data-dir={t}/prof", "--hide-scrollbars",
                                "--default-background-color=00000000", f"--screenshot={d / f'favicon-{px}.png'}",
                                f"--window-size={px},{px}", p.as_uri()], capture_output=True, timeout=60)


if __name__ == "__main__":
    build()
    previews()
    print("\n".join(str(p) for p in sorted(OUT.glob("*-preview.png"))))

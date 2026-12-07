mAGI logo options, v3 (15 Nov 2026). Not wired into anything.

The owner's pick from v1 ("a-bus": blocky monoline letters, NERV orange/red) merged with the v2 "tittle" idea:
a lowercase m with one dot centred above it (over the middle stem, the m's optical centre).

All lettering is drawn from rectangles + quarter-round corners on a grid (U = 8 units):
cap height 7U, x-height 5U, dot = one stem square, dot top on the cap line. Same family as the bus wordmark
(square-cut terminals, rounded-rect bowls, flat colour). Paths only: no fonts, no strokes, no <text>.

  node/         node-preview.png          round RED dot (the bus's node). Mark: orange m + red dot.
  block/        block-preview.png         square ORANGE dot, one stem wide. Mark: ink m + orange dot.
  block-heavy/  block-heavy-preview.png   as block, stems 25% heavier at the same proportions.

Wordmark colour: m in ink (light grey on dark, near-black on light), AGI orange, dot in the accent. Mono: one ink.
Per variant: mark-{colour,mono}-on-{dark,light}.svg, wordmark-*.svg, lockup-*.svg (app tile + wordmark),
favicon-{dark,light}.svg + favicon-{dark,light}-{16,32,180,512}.png. 16 and 32 are drawn on the pixel grid
(favicon-*-16.svg / -32.svg: integer stems, counters and dot; the 32px round dot has half-alpha corners).

Palette: dark bg #0B0B0F, fg #E6E6EA; light bg #F4F4F2, fg #111114; orange #FF8C1A, red #E5322D.
Regenerate: cd src && python make.py {node|block|block-heavy}. Needs fonttools, skia-pathops, pillow, ImageMagick
with librsvg. (common.py's preview labels use Liberation Mono; label text only, not the logo.)

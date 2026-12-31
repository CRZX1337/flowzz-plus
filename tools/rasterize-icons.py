#!/usr/bin/env python3
"""Rasterisiert die zwischengespeicherten Highlight-SVGs zu 80x80-PNGs."""
import glob
import os

import cairosvg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'data', 'icon-svg-cache')
DST = os.path.join(ROOT, 'data', 'icon-png-cache')
os.makedirs(DST, exist_ok=True)

for svg in glob.glob(os.path.join(SRC, '*.svg')):
    h = os.path.basename(svg)[:-4]
    out = os.path.join(DST, h + '.png')
    if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(svg):
        continue
    try:
        png = cairosvg.svg2png(url=svg, output_width=80, output_height=80)
        with open(out, 'wb') as f:
            f.write(png)
    except Exception as e:
        print('skip', h, e, flush=True)
print('icons rasterized:', len(glob.glob(os.path.join(DST, '*.png'))), flush=True)

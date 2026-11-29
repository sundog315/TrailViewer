# -*- coding: utf-8 -*-
"""
Peek at specific frames: a few enlarged regions plus typical star cutouts.

    python peek.py "relative\\path\\to\\frame.fit" [...]

Read-only; writes review/peek_<name>.png
"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import trailmetrics as tm

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = r"E:\天文\原始记录\data\楚雄紫溪山"
OUT = os.path.join(HERE, "review")
REG, REG_ZOOM, CROP, ZOOM = 120, 5, 24, 8


def tile(img, star):
    py, px, _, _, _, _, pk, bg = star
    cy, cx, r = int(py), int(px), CROP // 2
    cut = img[cy - r:cy + r, cx - r:cx + r].astype(np.float64) - bg
    v = np.clip(cut / max(0.4 * (pk - bg), 1.0), 0, 1) ** 0.6
    return Image.fromarray((v * 255).astype(np.uint8)).resize((CROP * ZOOM,) * 2, Image.NEAREST)


def peek(rel, yc_frac=0.25, xc_frac=0.25):
    img, _ = tm.read_image(os.path.join(ROOT, rel))
    ny, nx = img.shape
    out, stars = tm.frame_metrics(os.path.join(ROOT, rel))
    sheet = Image.new("RGB", (3 * REG * REG_ZOOM + 20, REG * REG_ZOOM + CROP * ZOOM + 60), (20, 20, 20))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype("C:/Windows/Fonts/consolab.ttf", 20)
    draw.text((8, 6), f"{os.path.basename(rel)}   elong={out.get('elong', float('nan')):.3f} "
                      f"sig_min={out.get('sig_min', float('nan')):.2f} n={out['n_stars']}", fill="white", font=font)
    for k in range(3):
        yc, xc = int(ny * (yc_frac + 0.25 * k)), int(nx * (xc_frac + 0.22 * k))
        y0, x0 = yc - REG // 2, xc - REG // 2
        cut = img[y0:y0 + REG, x0:x0 + REG].astype(np.float64)
        v = (np.clip(tm.asinh_stretch(cut, np.median(cut), tm.robust_sigma(cut)), 0, 1) * 255).astype(np.uint8)
        sheet.paste(Image.fromarray(v).resize((REG * REG_ZOOM,) * 2, Image.BICUBIC), (k * (REG * REG_ZOOM + 10), 36))
    if len(stars):
        el = stars[:, 2] / stars[:, 3]
        idx = np.argsort(np.abs(el - np.median(el)))[:10]
        for i, j in enumerate(idx):
            sheet.paste(tile(img, stars[j]).convert("RGB"), (i * (CROP * ZOOM + 6), 36 + REG * REG_ZOOM + 10))
    name = "peek_" + os.path.splitext(os.path.basename(rel))[0][:70] + ".png"
    sheet.save(os.path.join(OUT, name))
    return name, out


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for rel in sys.argv[1:]:
        name, out = peek(rel)
        print(name, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in out.items()
                     if k in ("elong", "elong_p25", "elong_p75", "sig_min", "sig_maj", "n_stars", "pa", "pa_R")})

# -*- coding: utf-8 -*-
"""
Contact sheets for the frames the scan could not judge (verdict 无法自动判定):
six frames per sheet, each with one enlarged region around its brightest
object and the five brightest detections, so they can be judged by eye.

    python manual_sheets.py

Read-only; writes review/manual_*.png
"""
import os

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw

import trailmetrics as tm
import review

COLS, ROWS = 3, 2
REG, REG_ZOOM = 100, 3          # region around the brightest object
OBJ, OBJ_ZOOM, NOBJ = 48, 2, 5  # brightest-object cutouts
TOP = 82                       # three text lines above each cell's images
CELL_W = REG * REG_ZOOM
CELL_H = TOP + REG * REG_ZOOM + OBJ * OBJ_ZOOM + 26


def num(v, spec=".0f", none="—"):
    return format(v, spec) if pd.notna(v) else none


def cell(sheet, draw, img, r, x, y):
    path = os.path.join(review.ROOT, r.path)
    objs = tm.bright_objects(path, n=NOBJ)
    name = os.path.basename(r.path).rsplit(".", 1)[0]
    draw.text((x + 4, y + 2), name[:34], fill="white", font=review.font(17, True))
    draw.text((x + 4, y + 26), f"elong {num(r.elong, '.2f')}   拖尾 {num(r.trail_arcsec, '.1f')}\"   星数 {num(r.n_stars, 'd')}",
              fill=(170, 200, 230), font=review.font(15))
    draw.text((x + 4, y + 46), f"通道 {r['pass']}   背景 {num(r.bg_med)}   噪声 {num(r.sigma, '.1f')}",
              fill=(170, 200, 230), font=review.font(15))
    if not objs:
        return
    py, px = objs[0][0], objs[0][1]
    h = REG // 2
    y0, x0 = np.clip(py - h, 0, img.shape[0] - REG), np.clip(px - h, 0, img.shape[1] - REG)
    cut = img[y0:y0 + REG, x0:x0 + REG].astype(np.float64)
    v = (np.clip(tm.asinh_stretch(cut, np.median(cut), tm.robust_sigma(cut)), 0, 1) * 255).astype(np.uint8)
    sheet.paste(Image.fromarray(v).convert("RGB").resize((REG * REG_ZOOM,) * 2, Image.BICUBIC), (x, y + TOP))
    for i, (oy, ox, flux, npix, _) in enumerate(objs):
        if oy < OBJ or ox < OBJ or oy >= img.shape[0] - OBJ or ox >= img.shape[1] - OBJ:
            continue                      # too close to the frame edge for a cutout
        h = OBJ // 2
        sub = img[oy - h:oy + h, ox - h:ox + h].astype(np.float64)
        sub = sub - np.median(np.r_[sub[0], sub[-1], sub[:, 0], sub[:, -1]])
        # one absolute stretch for all tiles, so smeared and sharp objects compare directly
        v = np.clip(np.arcsinh(np.maximum(sub, 0) / 8.0) / np.arcsinh(300.0), 0, 1)
        tile = Image.fromarray((v * 255).astype(np.uint8)).convert("RGB").resize((OBJ * OBJ_ZOOM,) * 2, Image.NEAREST)
        ox_ = x + 4 + i * (OBJ * OBJ_ZOOM + 4)
        sheet.paste(tile, (ox_, y + TOP + REG * REG_ZOOM + 4))
        draw.text((ox_, y + CELL_H - 22), f"npix {npix}", fill=(170, 200, 230), font=review.font(14))


def main():
    d = review.load()
    manual = d[(d.verdict == "无法自动判定") | (d["pass"] == "relaxed")].sort_values(["pass", "folder", "path"])
    print(f"{len(manual)} frames to look at")
    out = []
    for s in range(0, len(manual), COLS * ROWS):
        part = manual.iloc[s:s + COLS * ROWS]
        sheet = Image.new("RGB", (COLS * (CELL_W + 8), 56 + ROWS * CELL_H), (18, 18, 18))
        draw = ImageDraw.Draw(sheet)
        draw.text((10, 10), f"需人工确认的帧  {s // (COLS * ROWS) + 1}：上 = 最亮目标附近 100×100 像素放大 3 倍，下 = 最亮的 5 个目标各 48×48 像素",
                  fill="white", font=review.font(20, True))
        for i, (_, r) in enumerate(part.iterrows()):
            img, _ = tm.read_image(os.path.join(review.ROOT, r.path))
            cell(sheet, draw, img, r, (i % COLS) * (CELL_W + 8), 56 + (i // COLS) * CELL_H)
        path = os.path.join(review.OUT, f"manual_{s // (COLS * ROWS) + 1:02d}.png")
        sheet.save(path)
        out.append(path)
        print(" ->", path, [os.path.basename(p)[:40] for p in part.path])
    return out


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""
Review artefacts built from scan_results.csv (everything here is read-only
with respect to the data tree):

  gallery  review/阈值参考图.png        typical star cutouts at each elongation level
  viewer   review/阈值参考图_视场.png   the same levels the way they look in a viewer
  report   拖尾筛查报告.xlsx              per-night / per-target summaries, per-frame verdicts

    python review.py gallery|viewer|report|all
"""
import os
import sys

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

import appdir
import trailmetrics as tm

HERE = appdir.app_dir()          # results, reports and review images; next to the program when packaged
ROOT = r"E:\天文\原始记录\data\楚雄紫溪山"    # default data folder; the viewer can point elsewhere
SCAN = os.path.join(HERE, "scan_results.csv")
OUT = os.path.join(HERE, "review")
FONT = "C:/Windows/Fonts/msyh.ttc"          # Microsoft YaHei: covers Chinese and Latin

# Verdict bands on the frame's median elongation `elong`. The gallery shows what
# each level looks like; they are a proposal until the user picks a threshold.
BANDS = [(1.35, "严重拖尾"), (1.25, "明显拖尾"), (1.15, "轻微拉长"), (0.0, "正常")]
# stars stretched in different directions across the field, each region keeping
# its own direction: the signature of astigmatism / sensor tilt, not of guiding
DISTORTED = "星点变形(方向不一)"
VERDICTS = [b[1] for b in BANDS[:2]] + [DISTORTED] + [b[1] for b in BANDS[2:]] + ["无法自动判定"]
NUMERIC = ["exptime", "n_det", "n_stars", "snr_med", "elong", "elong_p10", "elong_p25", "elong_p75",
           "elong_p90", "elong_c", "frac_elong", "frac_elong15", "sig_min", "sig_maj", "fwhm_min_px",
           "fwhm_min_arcsec", "trail_px", "trail_arcsec", "pa", "pa_R", "pa_R_cell", "bg_med", "sigma",
           "frac_sat", "scale", "t_sec"]
COLUMNS = {   # scan_results.csv -> report
    "path": "文件路径", "folder": "目标文件夹", "night": "夜晚(UTC)", "object": "目标", "filter": "滤镜",
    "exptime": "曝光(s)", "software": "采集软件", "n_stars": "拟合星数", "snr_med": "星点信噪比",
    "fwhm_min_px": "FWHM(px)", "fwhm_min_arcsec": "FWHM(角秒)", "trail_px": "拖尾长度(px)",
    "trail_arcsec": "拖尾长度(角秒)", "elong": "椭圆度", "elong_c": "椭圆度(噪声校正)",
    "elong_p90": "椭圆度P90", "pa": "拖尾方向(度)", "pa_R": "方向一致性", "bg_med": "背景(ADU)",
    "sigma": "噪声(ADU)", "pass": "测量通道", "pa_R_cell": "分区内方向一致性", "同夜帧数": "同夜帧数",
    "同夜中位椭圆度": "同夜中位椭圆度",
    "同夜基准拖尾(角秒)": "同夜基准拖尾(角秒)", "拖尾超出同夜基准(角秒)": "拖尾超出同夜基准(角秒)",
    "备注": "备注", "verdict": "判定",
}
# session = one target on one night; the chronic smear level differs between
# targets and years, so each frame is also compared with its own session
SESSION_COLS = ["同夜帧数", "同夜中位椭圆度", "同夜基准拖尾(角秒)", "拖尾超出同夜基准(角秒)"]


def add_session(d):
    """Append the session-relative columns and a remark column."""
    key = [d.folder, d.night]
    g = d.groupby(key)
    d["同夜帧数"] = g["path"].transform("size")
    d["同夜中位椭圆度"] = g["elong"].transform("median")
    d["同夜基准拖尾(角秒)"] = g["trail_arcsec"].transform(lambda s: s.quantile(0.2) if s.notna().sum() >= 5 else np.nan)
    d["拖尾超出同夜基准(角秒)"] = d.trail_arcsec - d["同夜基准拖尾(角秒)"]
    d["备注"] = ""
    d.loc[d.n_stars < 30, "备注"] = "拟合星点偏少，指标波动会大一些"
    d.loc[d["pass"] == "relaxed", "备注"] = "星点太暗或被拉成线，用放宽参数测得，建议看图确认"
    shake = d.verdict.isin(["严重拖尾", "明显拖尾"]) & (d.pa_R < 0.5)
    d.loc[shake, "备注"] = "星点拉长但方向不一致：更像曝光期间抖动，而不是匀速拖尾"
    d.loc[d.verdict == DISTORTED, "备注"] = "各处星点朝不同方向拉长、每个分区内部方向一致：像散或传感器倾斜一类光路问题的特征，不是同向拖尾"
    return d


def font(size, bold=False):
    try:
        return ImageFont.truetype(FONT.replace(".ttc", "bd.ttc") if bold else FONT, size)
    except OSError:
        return ImageFont.load_default()


def load():
    d = pd.read_csv(SCAN, on_bad_lines="skip")     # the scan may still be appending
    extra = os.path.join(HERE, "scan_extra.csv")   # pa_R_cell for frames scanned before it existed
    if "pa_R_cell" not in d.columns and os.path.exists(extra):
        d = d.merge(pd.read_csv(extra), on="path", how="left")
    for c in NUMERIC:
        if c in d.columns:
            d[c] = pd.to_numeric(d[c], errors="coerce")
    d["verdict"] = [verdict(r) for _, r in d.iterrows()]
    return add_session(d)


def verdict(r):
    if pd.notna(r.get("error")) or pd.isna(r.get("elong")):
        return "无法自动判定"
    if r.get("pass") != "normal":
        # relaxed pass (faint / smeared stars): noise alone inflates round objects
        # to ~1.25, so only a large elongation - stars smeared into streaks - is trusted
        return "严重拖尾" if r.elong >= 1.5 else "无法自动判定"
    if r.elong >= 1.25 and r.pa_R < 0.3 and r.get("pa_R_cell", np.nan) >= 0.6:
        return DISTORTED
    return next(name for lo, name in BANDS if r.elong >= lo)


# ---------------------------------------------------------------- star cutouts

def typical_stars(stars, n=4, clear=12):
    """Indices of n isolated stars whose elongation is close to the frame
    median, spread over the field. `clear` is the minimum distance to any
    other measured star, so that no neighbour shows up in the cutout."""
    el = stars[:, 2] / stars[:, 3]
    cand = np.argsort(np.abs(el - np.median(el)))
    pos_all = stars[:, :2]
    near = [np.min(np.hypot(pos_all[:, 0] - stars[k, 0], pos_all[:, 1] - stars[k, 1]) + (np.arange(len(stars)) == k) * 1e9) >= clear
            for k in cand]
    cand = cand[np.array(near)][:40]
    if not len(cand):
        cand = np.argsort(np.abs(el - np.median(el)))[:40]
    pos = stars[cand, :2]
    chosen = [0]                     # indices into cand; farthest-point selection spreads them
    while len(chosen) < min(n, len(cand)):
        dist = np.min(np.hypot(pos[:, None, 0] - pos[chosen][None, :, 0],
                               pos[:, None, 1] - pos[chosen][None, :, 1]), axis=1)
        dist[chosen] = -1
        chosen.append(int(np.argmax(dist)))
    return cand[chosen]


TILE = 144   # screen size of one star cutout, pixels


def tile(img, star, fwhm_px, scale=True):
    """Cutout around a star, enlarged to about TILE pixels. The crop follows
    the star's size (about 10 FWHM wide), so that tight and wide stars appear
    at a similar scale and their shapes can be compared directly."""
    py, px, _, _, _, _, pk, bg = star
    crop = int(np.clip(round(10 * fwhm_px) // 2 * 2 + 1, 15, 33))
    zoom = max(1, TILE // crop)
    cy, cx, r = int(round(py)), int(round(px)), crop // 2
    cut = img[cy - r:cy + r + 1, cx - r:cx + r + 1].astype(np.float64) - bg
    if not 0.5 * pk <= float(cut.max()) <= 1.3 * pk:     # a neighbour or a bloom in the cutout
        return None
    v = np.clip(cut / max(0.4 * (pk - bg), 1.0), 0, 1) ** 0.6 if scale else \
        np.clip(np.arcsinh(np.maximum(cut, 0) / (0.05 * (pk - bg))) / np.arcsinh(20.0), 0, 1)
    t = Image.fromarray((v * 255).astype(np.uint8)).resize((crop * zoom,) * 2, Image.NEAREST)
    cell = Image.new("L", (TILE, TILE), 12)
    cell.paste(t, ((TILE - t.width) // 2, (TILE - t.height) // 2))
    return cell


def size_class(fwhm):
    return int(np.digitize(fwhm, [1.7, 2.5]))          # 0 tight, 1 medium, 2 wide stars


def pick_frames(d, lv, n=3, tol=0.012):
    """Up to n frames with elongation near lv: one per star-size class where
    possible, all from different targets."""
    ok = d[(d["pass"] == "normal") & (d.n_stars >= 40)]
    c = ok[(ok.elong - lv).abs() <= tol]
    if c.empty:
        c = ok
    c = c.assign(diff=(c.elong - lv).abs()).sort_values("diff")
    chosen = []
    for cls in (0, 1, 2):
        for _, r in c.iterrows():
            if size_class(r.fwhm_min_px) == cls and r.folder not in [x.folder for x in chosen]:
                chosen.append(r)
                break
    for _, r in c.iterrows():
        if len(chosen) >= n:
            break
        if r.folder not in [x.folder for x in chosen] and all(r.path != x.path for x in chosen):
            chosen.append(r)
    return chosen[:n]


def short(r):
    return os.path.basename(r.path).rsplit(".", 1)[0]


def gallery(d, levels=(1.02, 1.06, 1.10, 1.15, 1.20, 1.25, 1.30, 1.40, 1.55, 1.80, 2.20)):
    per = 4
    t = TILE
    label_w, row_h, head = 300, t + 46, 70
    sheet = Image.new("RGB", (label_w + 3 * per * t, head + len(levels) * row_h), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    draw.text((12, 10), "星点拖尾参考图  每格 = 一颗典型星，裁剪范围随星点大小变化（约 10 倍半高宽），放大到相同显示尺寸", fill="white", font=font(23, True))
    draw.text((12, 42), "行 = 整帧椭圆度 elong（长轴/短轴，全帧星点中位数）；每行 3 帧 × 4 颗典型星，每颗星按自身峰值归一化。",
              fill=(170, 200, 230), font=font(16))
    f_band, f_note = font(26, True), font(15)
    for i, lv in enumerate(levels):
        frames = pick_frames(d, lv)
        y0 = head + i * row_h
        if frames:
            r0 = frames[0]
            band = next(name for lo, name in BANDS if r0.elong >= lo)
            draw.text((12, y0 + 20), f"elong {r0.elong:.2f}", fill="white", font=font(30, True))
            draw.text((12, y0 + 62), f"暂定：{band}", fill=(255, 220, 120), font=f_band)
            draw.text((12, y0 + 100), f"拖尾 {np.median([r.trail_arcsec for r in frames]):.1f}\"（三帧中位）",
                      fill=(170, 200, 230), font=f_note)
        for j, r in enumerate(frames):
            img, _ = tm.read_image(os.path.join(ROOT, r.path))
            out, stars = tm.frame_metrics(os.path.join(ROOT, r.path))
            if not len(stars):
                continue
            picks = [c for c in (tile(img, stars[idx], out["fwhm_min_px"]) for idx in typical_stars(stars, 12)) if c]
            for k, cut in enumerate(picks[:per]):
                sheet.paste(cut.convert("RGB"), (label_w + (j * per + k) * TILE, y0))
            draw.text((label_w + j * per * t + 4, y0 + t + 2),
                      f"{short(r)[:34]}", fill="white", font=f_note)
            draw.text((label_w + j * per * t + 4, y0 + t + 22),
                      f"FWHM {out['fwhm_min_px']:.2f} px   拖尾 {out['trail_px']:.2f} px = {out['trail_px'] * tm.SCALE_ARCSEC:.1f}\""
                      f"   R {out['pa_R']:.2f}", fill=(170, 200, 230), font=f_note)
    path = os.path.join(OUT, "阈值参考图.png")
    sheet.save(path)
    return path


def viewer(d, levels=(1.06, 1.12, 1.18, 1.25, 1.32, 1.45)):
    """What each level looks like zoomed in a viewer: one star-rich 160x160 px
    region per frame, x4, same stretch for all."""
    size, zoom = 160, 4
    t = size * zoom
    cols = 3
    rows = (len(levels) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * t, 64 + rows * (t + 64)), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    draw.text((12, 10), "在看图软件里放大后的观感  每格 = 160×160 像素放大 4 倍（非对称双曲正弦拉伸）", fill="white", font=font(24, True))
    for i, lv in enumerate(levels):
        frames = [r for r in pick_frames(d, lv, n=3) if size_class(r.fwhm_min_px) == 1] or pick_frames(d, lv, n=1)
        if not frames:
            continue
        r = frames[0]
        img, _ = tm.read_image(os.path.join(ROOT, r.path))
        out, stars = tm.frame_metrics(os.path.join(ROOT, r.path))
        # the typical star with the most company gives a representative region
        idx = typical_stars(stars, 12)
        counts = [np.sum(np.hypot(stars[:, 0] - stars[k, 0], stars[:, 1] - stars[k, 1]) < 80) for k in idx]
        best = idx[int(np.argmax(counts))]
        cy, cx = int(stars[best, 0]), int(stars[best, 1])
        y0, x0 = np.clip(cy - size // 2, 0, img.shape[0] - size), np.clip(cx - size // 2, 0, img.shape[1] - size)
        cut = img[y0:y0 + size, x0:x0 + size].astype(np.float64)
        v = (np.clip(tm.asinh_stretch(cut, np.median(cut), tm.robust_sigma(cut)), 0, 1) * 255).astype(np.uint8)
        gx, gy = (i % cols) * t, 64 + (i // cols) * (t + 64)
        sheet.paste(Image.fromarray(v).convert("RGB").resize((t, t), Image.BICUBIC), (gx, gy))
        draw.text((gx + 8, gy + t + 2), f"elong {out['elong']:.2f}    FWHM {out['fwhm_min_px']:.2f} px    "
                                         f"拖尾 {out['trail_px'] * tm.SCALE_ARCSEC:.1f}\"", fill="white", font=font(20, True))
        draw.text((gx + 8, gy + t + 30), short(r)[:36], fill=(170, 200, 230), font=font(16))
    path = os.path.join(OUT, "阈值参考图_视场.png")
    sheet.save(path)
    return path


# ---------------------------------------------------------------- report

def summarize(g):
    return pd.Series({
        "帧数": len(g),
        "夜晚数": g.night.nunique(),
        "目标": "、".join(sorted(g.folder.unique()))[:80],
        "曝光(s)": "/".join(str(int(x)) for x in sorted(g.exptime.dropna().unique())),
        "FWHM中位(角秒)": g.fwhm_min_arcsec.median(),
        "拖尾中位(角秒)": g.trail_arcsec.median(),
        "拖尾最大(角秒)": g.trail_arcsec.max(),
        "椭圆度中位": g.elong.median(),
        "椭圆度最大": g.elong.max(),
        **{v: int((g.verdict == v).sum()) for v in VERDICTS},
    })


README = [
    ["天文原始帧拖尾筛查报告"],
    [""],
    ["数据目录", ROOT],
    ["测量方法", "对每帧自动挑选最亮的约 100–200 颗未饱和星点，逐星做像素积分的椭圆高斯拟合，"
                 "再取全帧中位数。拟合不依赖星点大小，对欠采样星点无偏（合成星测试偏差 <2%）。"],
    ["FWHM(角秒)", "星点短轴半高全宽 = 该帧的视宁度/合焦水平，1.733 角秒/像素。"],
    ["拖尾长度(角秒)", "等效匀速拖尾长度：把圆星拉成所测椭圆所需的拖尾长度，已扣除噪声造成的假拉长。0 表示没有同向拖尾。"],
    ["椭圆度", "长轴/短轴的全帧中位数，反映肉眼观感。噪声会略微抬高它（星点信噪比 100 时约 +0.03，300 时约 +0.01）。"],
    ["方向一致性", "被拉长的星点朝向是否一致：接近 1 = 全视场同向（导星/跟踪问题）；接近 0 = 方向杂乱（光路问题或噪声）。"],
    ["测量通道", "normal = 正常测量；relaxed = 星点太少或太暗，用放宽的参数测量，结论可信度低，需人工看图。"],
    ["判定", "暂定分档：正常 <1.15，轻微拉长 1.15–1.25，明显拖尾 1.25–1.35，严重拖尾 ≥1.35。阈值尚未最终确定。"],
    ["星点变形(方向不一)", "星点明显拉长，但各处方向不同（且每个分区内部方向一致）：是像散、传感器倾斜一类光路问题的特征，"
                          "不是导星拖尾。是否清理请另行判断。"],
    ["同夜基准拖尾(角秒)", "同一目标同一夜晚中拖尾最小的 20% 帧的拖尾长度中位数（不足 5 帧时留空）。"
                          "拖尾明显超出它的帧，是当晚相对较差的帧；整晚都超出，则是整晚的问题。"],
    ["说明", "轻微拉长一档（1.15–1.25）在特写下基本看不出拉长，约等于这套系统的日常水平，建议保留。"],
    ["重要说明", "本报告只读取数据，没有移动或删除任何文件。清理前请先确认阈值。"],
]


def report(d):
    from openpyxl.utils import get_column_letter
    # worst first
    per_frame = d.assign(_o=pd.Categorical(d.verdict, VERDICTS, ordered=True)).sort_values(
        ["_o", "trail_arcsec"], ascending=[True, False])
    per_frame = per_frame[list(COLUMNS)].rename(columns=COLUMNS)
    manual = per_frame[per_frame["判定"] == "无法自动判定"]
    night = d.groupby("night").apply(summarize).reset_index().rename(columns={"night": "夜晚(UTC)"})
    target = d.groupby("folder").apply(summarize).reset_index().rename(columns={"folder": "目标文件夹"})
    target = target.sort_values(["严重拖尾", "明显拖尾"], ascending=False)
    readme = pd.DataFrame(README)
    path = os.path.join(HERE, "拖尾筛查报告.xlsx")
    sheets = (("说明", readme, None), ("按夜晚汇总", night, "B2"), ("按目标汇总", target, "B2"),
              ("全部帧", per_frame, "A2"), ("需人工确认", manual, "A2"))
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df, freeze in sheets:
            header = name != "说明"
            df.to_excel(xw, sheet_name=name, index=False, header=header)
            ws = xw.sheets[name]
            if freeze:
                ws.freeze_panes = freeze
            for i, col in enumerate(df.columns, 1):
                if not header:
                    widths = [_display_width(str(v)) for v in df[col]]
                else:
                    widths = [_display_width(str(col))] + [_display_width(str(v)) for v in df[col].head(500)]
                ws.column_dimensions[get_column_letter(i)].width = min(max(10, max(widths) + 2), 95)
    return path, per_frame, manual


def _display_width(s):
    """Rough Excel column width of a string: CJK characters count double."""
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in s)


def main():
    os.makedirs(OUT, exist_ok=True)
    d = load()
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    print(f"{len(d)} frames in {SCAN}")
    if what in ("gallery", "all"):
        print("gallery  ->", gallery(d))
    if what in ("viewer", "all"):
        print("viewer   ->", viewer(d))
    if what in ("report", "all"):
        path, per_frame, manual = report(d)
        print("report   ->", path)
        print(per_frame["判定"].value_counts().reindex(VERDICTS).to_string())
        print(f"\n需人工确认: {len(manual)} 帧")


if __name__ == "__main__":
    main()

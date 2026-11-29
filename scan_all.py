# -*- coding: utf-8 -*-
"""
Measurement of every light frame under ROOT with trailmetrics -> scan_results.csv

    python scan_all.py [workers] [--full]

rescan() serves the command line and the viewer's 重新扫描 button alike: it
surveys the headers (which finds new files and rows whose file is gone), then
measures every light frame without a row - all of them with --full. Flats,
darks and SGP's DSS mosaic cache are skipped. Frames the normal pass cannot
measure are re-measured with the relaxed pass and marked as such. Results are
appended as they arrive, so an interrupted scan simply continues. forget()
drops the rows of files that were deleted. Nothing is ever written into the
data tree.
"""
import csv
import os
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from functools import partial

import pandas as pd
from astropy.io import fits

import appdir
import survey_headers
import trailmetrics as tm

HERE = appdir.app_dir()          # the results table lives next to the program when packaged
ROOT = r"E:\天文\原始记录\data\楚雄紫溪山"    # default data folder; the viewer lets the user pick another
OUT = os.path.join(HERE, "scan_results.csv")
SKIP_FOLDERS = {"FlatWizard", "focus"}
SKIP_PATH_PARTS = ("MosaicCache",)

COLUMNS = ["path", "folder", "night", "object", "filter", "exptime", "software", "gain", "bin",
           "naxis1", "naxis2", "dtype", "pass", "n_det", "n_stars", "snr_med", "elong", "elong_p10",
           "elong_p25", "elong_p75", "elong_p90", "elong_c", "frac_elong", "frac_elong15", "sig_min",
           "sig_maj", "fwhm_min_px", "fwhm_min_arcsec", "trail_px", "trail_arcsec", "pa", "pa_R", "pa_R_cell",
           "grid_elong", "grid_pa", "bg_med", "sigma", "frac_sat", "scale", "t_sec", "error"]


def light_frames(h):
    """Relative paths of the light frames in a header table (see survey_headers)."""
    typ = h["IMAGETYP"].fillna("").astype(str).str.upper()
    folder = h["path"].map(lambda p: p.replace("/", os.sep).split(os.sep)[0])
    keep = (typ.str.startswith("LIGHT") | (typ == "")) & ~folder.isin(SKIP_FOLDERS)
    keep &= ~h["path"].str.contains("|".join(SKIP_PATH_PARTS))
    return h.loc[keep & h["error"].isna(), "path"].tolist()


def todo():
    """(frames still to measure, number of light frames), from headers.csv and
    the results so far."""
    rels = light_frames(pd.read_csv(survey_headers.OUT))
    done = set()
    if os.path.exists(OUT):
        old = pd.read_csv(OUT, on_bad_lines="skip", keep_default_na=False)
        if set(old.columns) == set(COLUMNS):
            done = set(old["path"])
        else:                              # layout of an older measurement version
            os.replace(OUT, _backup_path(OUT))
    return [r for r in rels if r not in done], len(rels)


def job(rel, root=ROOT):
    path = os.path.join(root, rel)
    t0 = time.time()
    rec = {c: None for c in COLUMNS}
    rec.update(path=rel, folder=rel.replace("/", os.sep).split(os.sep)[0])
    try:
        with fits.open(path, memmap=False) as h:
            hdr = h[0].header
            rec["dtype"] = str(h[0].data.dtype)
            rec["object"] = (hdr.get("OBJECT") or "").strip() or None
            rec["filter"] = (hdr.get("FILTER") or "").strip() or None
            rec["software"] = (hdr.get("SWCREATE") or hdr.get("CREATOR") or "").strip() or None
            rec["gain"] = hdr.get("GAIN")
            rec["bin"] = hdr.get("XBINNING")
            rec["scale"] = hdr.get("SCALE", hdr.get("PIXSCALE"))
            date = (hdr.get("DATE-OBS") or hdr.get("DATE-LOC") or "").strip()
        rec["night"] = date[:10] or None
        rec["exptime"] = hdr.get("EXPOSURE", hdr.get("EXPTIME"))

        out, _ = tm.frame_metrics(path)
        rec["pass"] = "normal"
        if out["n_stars"] < tm.MIN_STARS:      # low-confidence fallback
            out, _ = tm.frame_metrics(path, tm.RELAXED)
            rec["pass"] = "relaxed"
        rec.update({k: v for k, v in out.items() if k in COLUMNS})
        if out["n_stars"] >= tm.MIN_STARS:
            scale = rec["scale"] or tm.SCALE_ARCSEC
            rec["fwhm_min_arcsec"] = out["fwhm_min_px"] * scale
            rec["trail_arcsec"] = out["trail_px"] * scale
    except Exception:
        rec["error"] = traceback.format_exc()[-300:].replace("\n", " | ")
    rec["t_sec"] = round(time.time() - t0, 2)
    return rec


def _backup_path(out):
    return out[:-4] + time.strftime("_before_%Y%m%d_%H%M%S") + ".csv" if out.endswith(".csv") else out + ".bak"


def _atomic_write(df):
    tmp = OUT + ".tmp"
    df.to_csv(tmp, index=False, encoding="utf-8")
    os.replace(tmp, OUT)


def forget(paths):
    """Drop the rows of `paths` (relative, as stored): their files were deleted.
    Returns how many rows went."""
    if not paths or not os.path.exists(OUT):
        return 0
    old = pd.read_csv(OUT, on_bad_lines="skip", keep_default_na=False)
    keep = ~old["path"].isin(set(paths))
    n = int((~keep).sum())
    if n:
        _atomic_write(old[keep])
    return n


def rescan(workers=16, full=False, progress=None, should_stop=None):
    """Bring scan_results.csv back in step with the data tree.

    1. survey the headers of every FITS under ROOT (headers.csv is rewritten),
    2. drop result rows whose file no longer exists,
    3. measure every light frame that has no row yet - all of them if `full`
       (the old table is kept as a dated backup).
    `progress(done, total, text)` is called from the calling thread;
    `should_stop()` returning True cancels between frames.
    Returns dict(found, total, measured, failed, pruned, cancelled).
    """
    progress = progress or (lambda done, total, text: None)

    files = survey_headers.find_files(ROOT)
    progress(0, len(files), "清点文件")
    headers, _ = survey_headers.survey(ROOT, lambda d, n: progress(d, n, "清点文件"))
    headers.to_csv(survey_headers.OUT, index=False, encoding="utf-8-sig")
    info = dict(found=len(files), total=0, measured=0, failed=0, pruned=0, cancelled=False)

    if os.path.exists(OUT):
        old = pd.read_csv(OUT, on_bad_lines="skip", keep_default_na=False)
        if full or set(old.columns) != set(COLUMNS):
            os.replace(OUT, _backup_path(OUT))          # measure everything again
        else:
            keep = old["path"].isin(set(headers["path"]))
            info["pruned"] = int((~keep).sum())
            if info["pruned"]:
                _atomic_write(old[keep])

    rels, total = todo()
    info["total"] = total
    if not rels:
        return info
    progress(0, len(rels), "测量")
    t0 = time.time()
    with open(OUT, "a", newline="", encoding="utf-8") as f, \
            ProcessPoolExecutor(max_workers=workers) as ex:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        if f.tell() == 0:
            w.writeheader()
        for i, rec in enumerate(ex.map(partial(job, root=ROOT), rels, chunksize=2), 1):
            w.writerow(rec)
            info["failed" if rec["error"] is not None else "measured"] += 1
            if i % 20 == 0 or i == len(rels):
                f.flush()
                left = (time.time() - t0) / i * (len(rels) - i)
                progress(i, len(rels), "测量，约还需 %d 分钟" % round(left / 60) if left > 60 else "测量")
            if should_stop and should_stop():
                info["cancelled"] = True
                ex.shutdown(wait=False, cancel_futures=True)
                break
    return info


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 16
    last = [0.0]

    def progress(done, total, text):
        if done == total or time.time() - last[0] >= 5:
            last[0] = time.time()
            print(f"  {text}  {done}/{total}", flush=True)

    t0 = time.time()
    info = rescan(workers, full="--full" in sys.argv, progress=progress)
    print(f"found {info['found']} files, {info['total']} light frames; measured {info['measured']} "
          f"(failed {info['failed']}), pruned {info['pruned']}"
          + (", CANCELLED" if info["cancelled"] else "") + f"  in {(time.time() - t0) / 60:.1f} min -> {OUT}", flush=True)


if __name__ == "__main__":
    main()

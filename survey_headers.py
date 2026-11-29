# -*- coding: utf-8 -*-
"""
Read-only inventory of every FITS header under ROOT -> headers.csv

Only headers are read (memmap), pixel data is never touched. scan_all.rescan()
calls survey() directly; the command line just writes the table to disk.

    python survey_headers.py [root]
"""
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
from astropy.io import fits

import appdir

ROOT = r"E:\天文\原始记录\data\楚雄紫溪山"
OUT = os.path.join(appdir.app_dir(), "headers.csv")     # next to the program when packaged

KEYS = [
    "IMAGETYP", "FRAME", "EXPTIME", "EXPOSURE", "FILTER", "XBINNING", "YBINNING",
    "GAIN", "OFFSET", "INSTRUME", "CAMERA", "SWCREATE", "CREATOR", "TELESCOP",
    "FOCALLEN", "FOCRATIO", "SCALE", "PIXSCALE", "CCD-TEMP", "SET-TEMP", "DATE-OBS",
    "OBJECT", "XPIXSZ", "YPIXSZ", "AIRMASS", "FOCPOS", "READOUTM", "NAXIS1", "NAXIS2",
    "BITPIX", "PIERSIDE", "RA", "DEC", "CENTALT",
]
# anything that might carry guiding statistics the two capture programs could have written
GUIDE_RE = re.compile(r"GUID|RMS|HFR|FWHM|SEEING|ERR|DRIFT|DITHER|ROT|SIGMA", re.I)


def find_files(root):
    out = []
    for dp, _, fn in os.walk(root):
        for f in fn:
            if f.lower().endswith((".fit", ".fits", ".fts")):
                out.append(os.path.join(dp, f))
    return sorted(out)


def one(path, root):
    rec = {"path": os.path.relpath(path, root)}
    try:
        with fits.open(path, memmap=True, lazy_load_hdus=True) as h:
            hdr = h[0].header
            rec["n_hdu"] = len(h)
            for k in KEYS:
                v = hdr.get(k)
                if isinstance(v, str):
                    v = v.strip() or None
                rec[k] = v
            if len(h) > 1:
                rec["hdu1"] = f"{type(h[1]).__name__}:{getattr(h[1].data, 'shape', None)}"
            guide_keys = {k for k in hdr if GUIDE_RE.search(k)}
    except Exception as e:  # keep going, report the broken file
        rec["error"] = repr(e)[:200]
        guide_keys = set()
    return rec, guide_keys


def survey(root=ROOT, progress=None):
    """Header table of every FITS under root: (DataFrame, Counter of the
    guide-related keywords met). `progress(done, total)` is called every 1000
    files. Paths in the table are relative to root."""
    files = find_files(root)
    recs, guide_counter = [], {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        for i, (rec, gk) in enumerate(ex.map(lambda p: one(p, root), files), 1):
            recs.append(rec)
            for k in gk:
                guide_counter[k] = guide_counter.get(k, 0) + 1
            if progress and i % 1000 == 0:
                progress(i, len(files))
    df = pd.DataFrame(recs)
    for col in ("IMAGETYP", "error"):       # absent when no file has them; scan_all relies on both
        if col not in df.columns:
            df[col] = None
    return df, guide_counter


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else ROOT
    t0 = time.time()
    df, guide_counter = survey(root, lambda i, n: print(f"  {i}/{n}  {time.time() - t0:.0f}s", flush=True))
    df.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"{len(df)} headers -> {OUT}  ({time.time() - t0:.0f}s)")
    print("guide-related keywords found:", dict(sorted(guide_counter.items())))


if __name__ == "__main__":
    main()

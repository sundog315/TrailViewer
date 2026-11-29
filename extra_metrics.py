# -*- coding: utf-8 -*-
"""
Supplementary metric for frames already in scan_results.csv that were scanned
before `pa_R_cell` existed: re-measure every elongated frame whose trailing
direction is not consistent (pa_R < 0.6) and write path / pa_R_cell to
scan_extra.csv. review.load() merges it.

    python extra_metrics.py [workers]
"""
import os
import sys
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

import trailmetrics as tm
import review

OUT = os.path.join(review.HERE, "scan_extra.csv")


def job(path):
    out, _ = tm.frame_metrics(os.path.join(review.ROOT, path))
    return dict(path=path, pa_R_cell=out.get("pa_R_cell"))


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    d = review.load()
    sel = d[(d.elong >= 1.15) & (d.pa_R < 0.6) & (d["pass"] == "normal")]
    done = set()
    if os.path.exists(OUT):
        done = set(pd.read_csv(OUT).path)
    todo = [p for p in sel.path if p not in done]
    print(f"{len(sel)} elongated frames without a consistent direction, {len(todo)} to re-measure")
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for r in ex.map(job, todo, chunksize=2):
            rows.append(r)
            if len(rows) % 25 == 0:
                print(f"  {len(rows)}/{len(todo)}", flush=True)
    new = pd.DataFrame(rows)
    if done:
        new = pd.concat([pd.read_csv(OUT), new], ignore_index=True)
    new.to_csv(OUT, index=False, encoding="utf-8")
    print(f"-> {OUT} ({len(new)} rows)")


if __name__ == "__main__":
    main()

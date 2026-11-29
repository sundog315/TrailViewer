# -*- coding: utf-8 -*-
"""
Unit test of the star-shape estimator on synthetic stars.

Pixel-integrated elliptical Gaussians with known size and elongation (10x
supersampled, random sub-pixel position and orientation, Gaussian noise) go
through the same initialisation, window rule, fit and frame reduction as the
real frames.

    python test_fit.py
"""
import numpy as np
import pandas as pd

import trailmetrics as tm

NOISE = 20.0          # ADU, typical of a 600-1200 s frame
SIG_MIN = [0.5, 0.6, 0.7, 0.85, 1.0, 1.3]
ELONG = [1.0, 1.08, 1.15, 1.25, 1.5]
ANY_BRIGHTNESS = tm.Params(min_snr=5.0)   # lets faint synthetic stars into the isophote step


def make(rng, n, s_min, elong, snr=None):
    """n synthetic stars on a 17x17 cutout, peak pixel at the centre. As in a
    trailed frame, all stars share one trailing direction (scatter 5 degrees)."""
    W, K = 17, 10
    X, Y = tm._supersampled(W, K)
    th = rng.uniform(0, np.pi) + rng.normal(0, np.deg2rad(5.0), n)
    x0, y0 = rng.uniform(-0.5, 0.5, (2, n))
    s_maj = s_min * elong
    if snr is None:   # amplitude up to tm.NORMAL.max_peak
        A = np.exp(rng.uniform(np.log(100 * NOISE), np.log(700 * NOISE), n))
    else:
        A = np.full(n, snr * NOISE)
    c, s = np.cos(th)[:, None], np.sin(th)[:, None]
    dx, dy = X[None] - x0[:, None], Y[None] - y0[:, None]
    u, v = dx * c + dy * s, dy * c - dx * s
    g = np.exp(-0.5 * (u * u / s_maj ** 2 + v * v / s_min ** 2))
    img = A[:, None, None] * g.reshape(n, W, K, W, K).mean(axis=(2, 4))
    return img + rng.normal(0, NOISE, img.shape)


def run(img):
    """The pipeline's way: isophotal moments -> window rule -> joint fit ->
    frame reduction. Returns the per-star table and the frame-level metrics.
    Stars too faint for an isophote get a plain starting guess."""
    c = 8
    iso = [tm.isophote(s, NOISE, ANY_BRIGHTNESS) or (0.7, 0.6, 0.0, 0.0, 0.0, float(s.max()))
           for s in img]
    h, k = tm._window_rule(float(np.median([i[0] for i in iso])), tm.NORMAL)
    cut = img[:, c - h:c + h + 1, c - h:c + h + 1]
    init = np.array([[i[5], np.clip(i[3], -1.5, 1.5), np.clip(i[4], -1.5, 1.5),
                      max(i[0], 0.6), max(i[1], 0.55), i[2]] for i in iso])
    q, rms = tm.fit_stars(cut.astype(np.float64), np.ones(cut.shape, bool), init, NOISE, k=k)
    rows = []
    for (A, x0, y0, s1, s2, th), e in zip(q, rms):
        a, b = (s1, s2) if s1 >= s2 else (s2, s1)
        rows.append((0.0, 0.0, a, b, np.degrees(th if s1 >= s2 else th + np.pi / 2) % 180.0, 0, A, 0.0))
    stars = np.array(rows)
    out = {"naxis1": 17, "naxis2": 17}
    tm._reduce(stars, out, NOISE)
    return stars, out


def accuracy():
    rng = np.random.default_rng(7)
    rows = []
    for s_min in SIG_MIN:
        for el in ELONG:
            stars, out = run(make(rng, 60, s_min, el))
            rows.append(dict(sig_min=s_min, elong=el,
                             min_bias=float(np.median(stars[:, 3])) / s_min - 1,
                             fit_elong=out["elong"], fit_elong_c=out["elong_c"],
                             trail_true=np.sqrt(12 * s_min ** 2 * (el ** 2 - 1)), trail_fit=out["trail_px"]))
    df = pd.DataFrame(rows)
    df["elong_bias"] = df.fit_elong / df.elong - 1
    df["elong_c_bias"] = df.fit_elong_c / df.elong - 1
    df["trail_rel_err"] = df.trail_fit / df.trail_true - 1
    pd.set_option("display.width", 200)
    print("ACCURACY: frame-level estimates, by true sigma_min / elongation")
    print(df.round(4).to_string(index=False))
    real = df[df.elong > 1.0]
    print("\n|elongation bias|: raw median %.4f, noise-corrected median %.4f; trail relative error median %+.4f, "
          "worst %+.4f; |sigma_min bias| max %.4f" % (
              df.elong_bias.abs().median(), df.elong_c_bias.abs().median(),
              real.trail_rel_err.median(), real.trail_rel_err.abs().max(), df.min_bias.abs().max()))


def noise_floor():
    """Perfectly ROUND stars by peak SNR: `elong` is inflated by noise (a >= b
    by convention), `trail_px` / `elong_c` must not be."""
    rng = np.random.default_rng(11)
    print("\nNOISE FLOOR: round stars, sigma_min 0.6 px, by peak SNR")
    print("   SNR   elong(raw)  elong_c   trail_px   fwhm_min_px (true 1.413)")
    for snr in (10, 15, 20, 40, 100, 300):
        _, out = run(make(rng, 400, 0.6, 1.0, snr=snr))
        print(f"  {snr:4d}   {out['elong']:9.3f}  {out['elong_c']:7.3f}   {out['trail_px']:8.3f}   "
              f"{out['fwhm_min_px']:10.3f}")


if __name__ == "__main__":
    accuracy()
    noise_floor()

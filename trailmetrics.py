# -*- coding: utf-8 -*-
"""
Per-frame star-shape metrics for trailing detection.

For every frame:
  1. detect sources above the noise, keep the brightest few hundred that are
     not bright enough to bloom or saturate,
  2. fit a pixel-integrated elliptical Gaussian to all of them at once (one
     sparse least-squares problem, so pixelisation does not bias the size of
     under-sampled stars),
  3. reduce the per-star shapes to frame-level numbers:

  fwhm     = 2.3548 * sigma_minor of the median star [px and arcsec]
             seeing + focus of the frame, independent of the trailing
  trail_px = sqrt(12 * median((sigma_maj^2 - sigma_min^2) * cos(2 (pa_i - pa))))
             length of a box-shaped trail that would turn a round star into the
             measured ellipse. The excess is signed along the frame's trailing
             direction: noise makes faint round stars look elongated in random
             directions, which cancels out, while a real trail does not.
  elong    = sigma_major / sigma_minor of the median star, as fitted
  elong_c  = sqrt(1 + trail_px^2 / (12 sigma_minor^2)): the elongation the
             frame has once the noise-induced inflation of `elong` is removed
  pa, pa_R = direction of the trailing (degrees, image x axis towards y) and
             the mean resultant length of the doubled position angles of the
             elongated stars (0 = random orientations, 1 = all parallel).
             A guiding error stretches every star in the same direction;
             optical problems stretch them in different directions.

Frames with too few stars for the normal pass are re-measured with RELAXED
(lower signal thresholds, wider windows); such results are low confidence.

This module only reads images. It never writes into the data tree.
"""
import numpy as np
from scipy import ndimage as ndi
from scipy.optimize import least_squares
from scipy.sparse import block_diag
from astropy.io import fits

SCALE_ARCSEC = 1.733       # 206.265 * 6 um pixel / 714 mm focal length
SAT_ADU = 65000
ISOPHOTE_FRAC = 0.15       # isophote used only to start the Gaussian fit
ISO_KSIG = 2.5
MIN_STARS = 15             # fewer measured stars than this -> try the relaxed pass
FRAME_METRICS = ["elong", "elong_p10", "elong_p25", "elong_p75", "elong_p90", "elong_c", "frac_elong",
                 "frac_elong15", "sig_min", "sig_maj", "trail_px", "fwhm_min_px", "pa", "pa_R", "pa_R_cell",
                 "snr_med"]


class Params:
    """Measurement settings. RELAXED is the fallback for frames the normal pass
    cannot measure: stars smeared into long faint streaks, or very few stars."""

    def __init__(self, **kw):
        self.hp_box = 31          # box size of the local-background high-pass filter
        self.det_ksig = 5.0       # detection threshold above the noise sigma
        self.cut_r = 8            # half size of the per-star cutout for background + isophote
        self.max_npix_det = 600   # largest detection (pixels above threshold) still called a star
        self.min_flux_ksig = 60.0  # lowest summed high-pass flux / noise of a candidate
        self.min_snr = 40.0       # lowest peak / noise accepted (the brightest stars are used first)
        self.max_peak = 15000.0   # brighter than this (ADU above sky) may bloom / saturate -> skip
        self.min_window = 7       # fit window sides, pixels: small for tight stars, large for trails
        self.max_window = 15
        self.k = 3                # sub-pixel samples per pixel and axis in the model (smallest windows)
        self.min_sig = 0.45       # thinner than this = hot pixel / cosmic ray
        self.max_sig = 2.5        # wider than this = galaxy, out-of-focus blob, bloom
        self.max_stars = 220      # stars fitted per frame
        self.max_rel_rms = 0.08   # fit rms / peak above this = not a clean single star
        vars(self).update(kw)


NORMAL = Params()
RELAXED = Params(hp_box=61, det_ksig=4.0, cut_r=12, max_npix_det=4000, min_flux_ksig=100.0,
                 min_snr=15.0, min_window=21, max_window=21, max_rel_rms=0.12,
                 min_sig=0.3, max_sig=8.0)

_SUP, _GRIDS = {}, {}


def _supersampled(W, k):
    """Coordinates of the k x k sub-pixel samples of a W x W window (pixel
    centres on integers, origin at the centre pixel), flattened so that a
    (W*k)^2 model array reshapes to (W, k, W, k)."""
    g = _SUP.get((W, k))
    if g is None:
        off = (np.arange(k) + 0.5) / k - 0.5
        c = np.arange(W) - W // 2
        xs = (c[:, None] + off[None, :]).ravel()
        X, Y = np.meshgrid(xs, xs)
        g = _SUP[(W, k)] = (X.ravel(), Y.ravel())
    return g


def _grids(n):
    g = _GRIDS.get(n)
    if g is None:
        yy, xx = np.mgrid[:n, :n]
        g = _GRIDS[n] = (yy - n // 2).astype(np.float64), (xx - n // 2).astype(np.float64)
    return g


def robust_sigma(a):
    med = np.median(a)
    return 1.4826 * np.median(np.abs(a - med)) + 1e-6


def read_image(path):
    """(image as float32, header). astropy refuses to memmap BZERO-scaled 16-bit
    data; a 32 MB read is cheap anyway."""
    with fits.open(path, memmap=False) as h:
        return np.asarray(h[0].data, dtype=np.float32), h[0].header


def detect(img, P):
    """Label map of the sources above the detection threshold, plus (npix,
    flux, mean ADU) per source. bincount + find_objects are used instead of
    ndi.maximum / center_of_mass: the latter argsort the whole 16-Mpixel label
    map (~4 s each)."""
    hp = img - ndi.uniform_filter(img, P.hp_box, mode="nearest").astype(np.float32)
    sigma = robust_sigma(hp[::5, ::5])
    lab, n = ndi.label(hp > P.det_ksig * sigma)
    if n:
        flat = lab.ravel()
        npix = np.bincount(flat, minlength=n + 1)[1:]
        flux = np.bincount(flat, weights=hp.ravel(), minlength=n + 1)[1:]
    else:
        npix = flux = np.zeros(0)
    return hp, sigma, lab, npix, flux, flux / np.maximum(npix, 1)


def isophote(sub, sigma, P=NORMAL):
    """Second moments of a star inside an isophote fixed at a fraction of its
    peak. `sub` is a background-subtracted cutout whose brightest pixel is the
    star. Returns (a, b, theta_rad, xm, ym, peak) with a >= b, or None if the
    object is not usable. Only used to start the Gaussian fit."""
    peak = float(sub.max())
    if peak > P.max_peak or peak < P.min_snr * sigma:
        return None
    thr = max(ISOPHOTE_FRAC * peak, ISO_KSIG * sigma)
    lab, _ = ndi.label(sub > thr)
    k = lab.flat[int(np.argmax(sub))]
    if k == 0:
        return None
    m = lab == k                     # only the star's own component, no neighbours
    if m[0, :].any() or m[-1, :].any() or m[:, 0].any() or m[:, -1].any():
        return None                  # runs off the cutout: too big or blended
    if int(m.sum()) < 3:
        return None
    yy, xx = _grids(sub.shape[0])
    w = np.where(m, np.maximum(sub, 0.0), 0.0)
    tot = w.sum()
    ym, xm = (w * yy).sum() / tot, (w * xx).sum() / tot
    sxx = (w * xx * xx).sum() / tot - xm * xm
    syy = (w * yy * yy).sum() / tot - ym * ym
    sxy = (w * xx * yy).sum() / tot - xm * ym
    tr, det = sxx + syy, sxx * syy - sxy * sxy
    disc = np.sqrt(max(tr * tr / 4.0 - det, 0.0))
    a = np.sqrt(max(tr / 2.0 + disc, 0.0))
    b = np.sqrt(max(tr / 2.0 - disc, 0.0))
    theta = (0.5 * np.arctan2(2.0 * sxy, sxx - syy)) % np.pi
    return a, b, theta, xm, ym, peak


def fit_stars(win, mask, init, noise, k):
    """Fit one pixel-integrated elliptical Gaussian to every star at once.

    win   (N, W, W) background-subtracted windows, peak near the centre
    mask  (N, W, W) True where the pixel belongs to the star (neighbouring
          detections are excluded)
    init  (N, 6) starting values [peak, x0, y0, sigma_1, sigma_2, theta_rad]
    Returns (N, 6) fitted values and (N,) fit rms as a fraction of the fitted peak.
    """
    N, W, _ = win.shape
    X, Y = _supersampled(W, k)
    w = np.where(mask, 1.0 / noise, 0.0)

    def model(p):
        q = p.reshape(N, 6)
        c, s = np.cos(q[:, 5])[:, None], np.sin(q[:, 5])[:, None]
        dx, dy = X[None, :] - q[:, 1, None], Y[None, :] - q[:, 2, None]
        u, v = dx * c + dy * s, dy * c - dx * s
        g = np.exp(-0.5 * (u * u / (q[:, 3] ** 2)[:, None] + v * v / (q[:, 4] ** 2)[:, None]))
        return q[:, 0, None, None] * g.reshape(N, W, k, W, k).mean(axis=(2, 4))

    p0 = init.ravel()
    lb = np.tile([0.0, -2.0, -2.0, 0.25, 0.25, -np.inf], N)
    ub = np.tile([np.inf, 2.0, 2.0, 12.0, 12.0, np.inf], N)
    x_scale = np.column_stack([np.maximum(init[:, 0], 1.0), np.full(N, 0.5), np.full(N, 0.5),
                               init[:, 3], init[:, 4], np.full(N, 0.5)]).ravel()
    # each star's parameters only affect its own window -> 7 evaluations per
    # Jacobian instead of 6 * N
    sparsity = block_diag([np.ones((W * W, 6))] * N, format="csr")
    res = least_squares(lambda p: ((model(p) - win) * w).ravel(), np.clip(p0, lb + 1e-6, ub - 1e-6),
                        jac_sparsity=sparsity, bounds=(lb, ub), x_scale=x_scale,
                        tr_solver="lsmr", max_nfev=40, ftol=1e-7, xtol=1e-7)
    x = res.x
    rms = np.sqrt((((model(x) - win) ** 2) * mask).sum(axis=(1, 2)) / np.maximum(mask.sum(axis=(1, 2)), 1))
    return x.reshape(N, 6), rms / np.maximum(x.reshape(N, 6)[:, 0], 1e-6)


def _window_rule(a_med, P):
    """(half size, sub-pixel samples per axis) of the fit window for a frame
    whose typical isophotal major axis is a_med: ~3.5 sigma of the major axis,
    so that neither tight stars nor long trails are cut off. Only the smallest
    windows (tight, under-sampled stars) need 3x3 sub-samples, wider ones manage
    with 2x2."""
    h = int(np.clip(round(2.6 * a_med) + 1, P.min_window // 2, P.max_window // 2))
    return h, (P.k if 2 * h + 1 <= P.min_window else 2)


def _slices(lab, cand):
    """Bounding-box slices of the label map, long enough to index by cand."""
    return ndi.find_objects(lab, max_label=int(cand[-1]))


def _measure(img, hp, lab, sigma, slices, cand, P):
    """Fit the candidate stars; returns the per-star table."""
    r = P.cut_r
    ny, nx = img.shape
    prep = []
    for k in cand:
        sl = slices[k - 1]
        sub = hp[sl]
        iy, ix = np.unravel_index(int(np.argmax(sub)), sub.shape)   # inside component k by construction
        py, px = sl[0].start + int(iy), sl[1].start + int(ix)
        if py < r + 1 or py >= ny - r - 1 or px < r + 1 or px >= nx - r - 1:
            continue
        cut = img[py - r:py + r + 1, px - r:px + r + 1].astype(np.float64)
        bg = np.median(np.r_[cut[:2].ravel(), cut[-2:].ravel(), cut[2:-2, :2].ravel(), cut[2:-2, -2:].ravel()])
        iso = isophote(cut - bg, sigma, P)
        if iso is not None:
            prep.append((py, px, k, bg, iso))
    if not prep:
        return np.zeros((0, 8))
    prep.sort(key=lambda p: -p[4][5])           # the brightest stars give the least noisy shapes
    prep = prep[:P.max_stars]

    # one window size for the whole frame
    h, k_sub = _window_rule(float(np.median([p[4][0] for p in prep])), P)
    wins, masks, init, keep = [], [], [], []
    for py, px, k, bg, (a, b, theta, xm, ym, peak) in prep:
        win = img[py - h:py + h + 1, px - h:px + h + 1].astype(np.float64) - bg
        lw = lab[py - h:py + h + 1, px - h:px + h + 1]
        mask = (lw == 0) | (lw == k)       # drop neighbouring detections from the fit
        if (win[~mask] > 0.25 * peak).any():
            continue                       # too crowded: the neighbour would bias the fit
        wins.append(win)
        masks.append(mask)
        init.append([peak, np.clip(xm, -1.5, 1.5), np.clip(ym, -1.5, 1.5), max(a, 0.6), max(b, 0.55), theta])
        keep.append((py, px, bg))
    if not keep:
        return np.zeros((0, 8))
    q, rms = fit_stars(np.array(wins), np.array(masks), np.array(init), sigma, k_sub)
    rows = []
    for (py, px, bg), (A, x0, y0, s1, s2, th), e in zip(keep, q, rms):
        if not (P.min_sig <= min(s1, s2) and max(s1, s2) <= P.max_sig):
            continue                   # hot pixel / cosmic ray, or galaxy / bloom
        if e > P.max_rel_rms or abs(x0) > 1.5 or abs(y0) > 1.5 or A > 1.2 * P.max_peak:
            continue                   # not a clean single star
        a, b = (s1, s2) if s1 >= s2 else (s2, s1)
        theta = th if s1 >= s2 else th + np.pi / 2
        rows.append((py + y0, px + x0, a, b, np.degrees(theta) % 180.0, 0, A, bg))
    return np.array(rows, dtype=np.float64).reshape(-1, 8)


def frame_metrics(path, P=NORMAL):
    """Measure one FITS frame. Returns (dict of frame-level metrics, structured
    array with one row per star: y, x, sigma_maj, sigma_min, theta_deg, unused,
    peak, bg)."""
    img, hdr = read_image(path)
    hp, sigma, lab, npix, flux, mean_adu = detect(img, P)
    n = int(lab.max())
    stars = np.zeros((0, 8))
    if n:
        # the mean of a star's pixels above the threshold is a fraction of its
        # peak, which keeps faint-but-extended objects out of the candidates
        ok = ((npix >= 3) & (npix <= P.max_npix_det) & (flux >= P.min_flux_ksig * sigma)
              & (mean_adu >= 0.3 * P.min_snr * sigma) & (mean_adu <= 0.5 * P.max_peak))
        cand = np.flatnonzero(ok) + 1
        truncated = len(cand) > P.max_stars
        if truncated:      # the brightest candidates give the least noisy shapes
            cand = np.sort(cand[np.argsort(mean_adu[cand - 1])[::-1][:P.max_stars]])
        if len(cand):
            stars = _measure(img, hp, lab, sigma, _slices(lab, cand), cand, P)
            if len(stars) < MIN_STARS and truncated:
                # richest fields: the brightest candidates are blended or blooming,
                # so measure a plain random sample of the candidates instead
                cand = np.sort(np.random.default_rng(0).choice(np.flatnonzero(ok) + 1, P.max_stars, replace=False))
                stars = _measure(img, hp, lab, sigma, _slices(lab, cand), cand, P)

    out = dict(naxis1=img.shape[1], naxis2=img.shape[0], sigma=float(sigma),
               bg_med=float(np.median(img[::8, ::8])), n_det=n,
               frac_sat=float((img >= SAT_ADU).mean()))
    _reduce(stars, out, sigma)
    return out, stars


def _reduce(stars, out, sigma):
    """Frame-level numbers from the per-star table."""
    if len(stars) < MIN_STARS:
        out.update({k: np.nan for k in FRAME_METRICS})
        out.update(n_stars=len(stars), grid_elong="", grid_pa="")
        return
    a, b, th = stars[:, 2], stars[:, 3], stars[:, 4]
    el = a / b
    # orientation of the clearly elongated half of the stars
    zm = np.exp(1j * np.deg2rad(2.0 * th[el >= np.median(el)])).mean()
    pa = float(np.degrees(0.5 * np.angle(zm)) % 180.0)
    # signed excess along that direction (see the module docstring)
    exc = (a * a - b * b) * np.cos(np.deg2rad(2.0 * (th - pa)))
    trail = np.sqrt(max(12.0 * float(np.median(exc)), 0.0))
    b_med = float(np.median(b))
    out.update(
        n_stars=len(stars),
        elong=float(np.median(el)),
        elong_p10=float(np.percentile(el, 10)), elong_p25=float(np.percentile(el, 25)),
        elong_p75=float(np.percentile(el, 75)), elong_p90=float(np.percentile(el, 90)),
        elong_c=float(np.sqrt(1.0 + trail * trail / (12.0 * b_med * b_med))),
        frac_elong=float((el > 1.25).mean()), frac_elong15=float((el > 1.15).mean()),
        sig_min=b_med, sig_maj=float(np.median(a)),
        trail_px=trail, fwhm_min_px=float(2.3548 * b_med),
        pa=pa, pa_R=float(abs(zm)),
        snr_med=float(np.median(stars[:, 6]) / sigma),
    )
    out["grid_elong"], out["grid_pa"] = _grid(stars, out["naxis2"], out["naxis1"])
    out["pa_R_cell"] = _cell_consistency(stars, out["naxis2"], out["naxis1"])


def _cell_consistency(stars, ny, nx, n=3):
    """Median, over the n x n field cells holding enough stars, of the mean
    resultant length of the doubled position angles (same statistic as pa_R,
    per cell). Tells apart the two ways a frame can be elongated in many
    directions at once: optical distortion (astigmatism / sensor tilt) changes
    direction from cell to cell but is consistent inside each one, erratic
    shaking during the exposure is inconsistent everywhere."""
    cy = np.minimum((stars[:, 0] * n / ny).astype(int), n - 1)
    cx = np.minimum((stars[:, 1] * n / nx).astype(int), n - 1)
    cell = cy * n + cx
    el = stars[:, 2] / stars[:, 3]
    r = []
    for c in range(n * n):
        s = cell == c
        if s.sum() >= 10:
            th = stars[s & (el >= np.median(el[s])), 4]
            r.append(abs(np.exp(1j * np.deg2rad(2.0 * th)).mean()))
    return float(np.median(r)) if r else np.nan


def _grid(stars, ny, nx, n=3):
    """Median elongation / mean PA of the stars in each cell of an n x n grid,
    as 'v;v;...' strings (row-major). Guides the optics-vs-guiding check:
    guiding stretches the whole field alike, tilt/rotation does not."""
    cy = np.minimum((stars[:, 0] * n / ny).astype(int), n - 1)
    cx = np.minimum((stars[:, 1] * n / nx).astype(int), n - 1)
    cell = cy * n + cx
    el = stars[:, 2] / stars[:, 3]
    e, p = [], []
    for c in range(n * n):
        s = cell == c
        if s.sum() >= 8:
            e.append(np.median(el[s]))
            sel = s & (el >= np.median(el[s]))
            p.append(np.degrees(0.5 * np.angle(np.exp(1j * np.deg2rad(2.0 * stars[sel, 4])).mean())) % 180.0)
        else:
            e.append(np.nan)
            p.append(np.nan)
    fmt = lambda v: ";".join("nan" if np.isnan(x) else f"{x:.3f}" for x in v)
    return fmt(e), fmt(p)


def bright_objects(path, P=RELAXED, n=40):
    """The n brightest detections of a frame: (y, x, flux, npix, slice).
    Used to look at frames the normal pass cannot measure."""
    img, _ = read_image(path)
    hp, _, lab, npix, flux, _ = detect(img, P)
    m = int(lab.max())
    if not m:
        return []
    ok = np.flatnonzero((npix >= 4) & (npix <= P.max_npix_det)) + 1
    top = ok[np.argsort(flux[ok])[::-1][:n]]
    slices = ndi.find_objects(lab, max_label=int(top.max()))
    out = []
    for k in top:
        sl = slices[k - 1]
        iy, ix = np.unravel_index(int(np.argmax(hp[sl])), hp[sl].shape)
        out.append((sl[0].start + int(iy), sl[1].start + int(ix), float(flux[k - 1]), int(npix[k - 1]), sl))
    return out


def asinh_stretch(cut, bg, sig):
    """Soft (asinh) stretch around the background, scaled by the noise."""
    x = (cut - bg) / (8.0 * sig + 1e-6)
    return np.arcsinh(np.maximum(x, -1.0)) / np.arcsinh(60.0)

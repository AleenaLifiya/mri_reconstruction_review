#!/usr/bin/env python
"""Same reconstruction, different evaluation protocol -> different PSNR / SSIM.

Take one interpolated brain volume and score it
under the protocol choices papers make silently:
  A  region          full FOV vs brain mask vs missing slices only vs bounding-box crop
  B  normalisation   raw / dtype data range / per-volume min-max / percentile clip / z-score / 8-bit
  C  SSIM code       skimage (default, Wang settings), torchmetrics, MONAI; 2-D and 3-D
  D  2-D vs 3-D      volume metric vs mean of per-slice metrics (axial / sagittal / coronal)

Each factor is varied ONE AT A TIME around a fixed reference protocol, so every spread is
attributable to that single choice. The reconstruction never changes. IR3C is scored through
the same protocols so we can also see whether the *gap* between two methods is protocol-stable.

CPU only. Usage:
    python protocol_sensitivity.py            # all subjects x R, writes the CSVs
"""
from __future__ import annotations

import os
os.environ.setdefault("OMP_NUM_THREADS", "4")
os.environ.setdefault("MKL_NUM_THREADS", "4")

import json
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
import pandas as pd
import torch
from skimage.metrics import structural_similarity as sk_ssim

torch.set_num_threads(4)

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PROTOCOL_DATA", HERE / "data"))
SUBJECTS = ["BraTS-GLI-00335-000", "BraTS-GLI-00129-000"]
RATES = [8, 4]
METHODS = {"linear": "linear_reconstruction.nii.gz", "IR3C": "ir3c_reconstruction.nii.gz"}
PSNR_CAP = 100.0   # value substituted for infinite per-slice PSNR (identical slices)


# ----------------------------------------------------------------------------- primitives
def psnr(gt, pr, data_range, region=None):
    d = (gt - pr) ** 2
    mse = d[region].mean() if region is not None else d.mean()
    return float("inf") if mse == 0 else float(10 * np.log10(data_range ** 2 / mse))


def ssim_map_3d(gt, pr, data_range):
    """skimage 3-D SSIM map with Wang et al. 2004 settings (Gaussian sigma 1.5)."""
    _, m = sk_ssim(gt, pr, data_range=data_range, gaussian_weights=True, sigma=1.5,
                   use_sample_covariance=False, full=True)
    return m


def sk2d(gt, pr, dr, wang, axis=2, slices=None):
    """Mean of per-slice 2-D skimage SSIM along `axis`."""
    idx = range(gt.shape[axis]) if slices is None else slices
    kw = dict(gaussian_weights=True, sigma=1.5, use_sample_covariance=False) if wang else {}
    vals = [sk_ssim(np.take(gt, i, axis), np.take(pr, i, axis), data_range=dr, **kw) for i in idx]
    return float(np.mean(vals))


def per_slice_psnr(gt, pr, dr, axis, slices):
    out = []
    for i in slices:
        g, p = np.take(gt, i, axis), np.take(pr, i, axis)
        out.append(psnr(g, p, dr))
    return np.array(out)


def tm_ssim(gt, pr, dims):
    from torchmetrics.functional import structural_similarity_index_measure as f
    g, p = torch.from_numpy(gt).float(), torch.from_numpy(pr).float()
    if dims == 2:   # axial slices as a batch: (Z,1,H,W)
        g, p = g.permute(2, 0, 1)[:, None], p.permute(2, 0, 1)[:, None]
        return float(f(p, g, data_range=1.0, gaussian_kernel=True, sigma=1.5, kernel_size=11))
    g, p = g[None, None], p[None, None]
    return float(f(p, g, data_range=1.0, gaussian_kernel=True, sigma=1.5, kernel_size=11))


def monai_ssim(gt, pr, dims):
    from monai.metrics import SSIMMetric
    g, p = torch.from_numpy(gt).float(), torch.from_numpy(pr).float()
    m = SSIMMetric(spatial_dims=dims, data_range=1.0)     # defaults: gaussian, 11, sigma 1.5
    if dims == 2:
        g, p = g.permute(2, 0, 1)[:, None], p.permute(2, 0, 1)[:, None]
    else:
        g, p = g[None, None], p[None, None]
    # oneDNN's JIT fails on aarch64 for an 11^3 3-D conv ("label is too far"); use the
    # native kernel instead -- numerically the same convolution.
    with torch.backends.mkldnn.flags(enabled=False):
        return float(m(p, g).mean())


def psnr_impls(gt, pr):
    """PSNR from three libraries on identical [0,1] data, data range 1."""
    from skimage.metrics import peak_signal_noise_ratio as skp
    from torchmetrics.functional import peak_signal_noise_ratio as tmp
    from monai.metrics import PSNRMetric
    g, p = torch.from_numpy(gt).float(), torch.from_numpy(pr).float()
    return {"skimage": float(skp(gt, pr, data_range=1.0)),
            "torchmetrics": float(tmp(p, g, data_range=1.0)),
            "MONAI": float(PSNRMetric(max_val=1.0)(p[None, None], g[None, None]).mean())}


# ----------------------------------------------------------------------------- protocols
def evaluate(gt_raw, pr_raw, known):
    """Return list of rows (factor, protocol, psnr, ssim). gt_raw is int16-valued float64."""
    rows = []
    add = lambda fac, name, p, s: rows.append(dict(factor=fac, protocol=name, psnr=p, ssim=s))
    gt, pr = gt_raw.astype(np.float64), pr_raw.astype(np.float64)
    dr_raw = gt.max() - gt.min()
    brain = gt > 0
    missing_z = np.where(~known)[0]
    miss3 = np.zeros_like(brain); miss3[:, :, missing_z] = True
    nz = np.argwhere(brain); lo, hi = nz.min(0), nz.max(0) + 1
    bbox = np.zeros_like(brain); bbox[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]] = True

    # ---- reference protocol: raw intensities, data range = GT max-min, full FOV, 3-D,
    #      skimage Gaussian SSIM.  Every row varies exactly one thing from this.
    smap = ssim_map_3d(gt, pr, dr_raw)

    # A  region (reference normalisation & SSIM; SSIM map averaged over the region)
    for name, reg in [("Full FOV, all slices", None),
                      ("Full FOV, missing slices only", miss3),
                      ("Brain bounding box, all slices", bbox),
                      ("Brain mask, all slices", brain),
                      ("Brain mask, missing slices only", brain & miss3)]:
        add("A", name, psnr(gt, pr, dr_raw, reg),
            float(smap.mean() if reg is None else smap[reg].mean()))

    # B  intensity normalisation (full FOV, 3-D)
    add("B", "Raw, range = GT max−min", rows[0]["psnr"], rows[0]["ssim"])
    dr_dtype = 65535.0  # skimage's inferred range for int16 data (dtype_range span)
    add("B", "Raw, range = int16 dtype", psnr(gt, pr, dr_dtype),
        float(ssim_map_3d(gt, pr, dr_dtype).mean()))
    g01 = (gt - gt.min()) / (gt.max() - gt.min())
    p01_own = (pr - pr.min()) / (pr.max() - pr.min())
    add("B", "Each volume min–max to [0,1]", psnr(g01, p01_own, 1.0),
        float(ssim_map_3d(g01, p01_own, 1.0).mean()))
    a, b = np.percentile(gt[brain], [0.5, 99.5])
    gp, pp = np.clip((gt - a) / (b - a), 0, 1), np.clip((pr - a) / (b - a), 0, 1)
    gp[~brain] = 0  # background stays 0 after the shift (a > 0)
    pp[pr == 0] = 0
    add("B", "Shared 0.5–99.5 pct clip to [0,1]", psnr(gp, pp, 1.0),
        float(ssim_map_3d(gp, pp, 1.0).mean()))
    zg = np.where(brain, (gt - gt[brain].mean()) / gt[brain].std(), 0)
    pm = pr > 0
    zp = np.where(pm, (pr - pr[pm].mean()) / pr[pm].std(), 0)
    drz = zg.max() - zg.min()
    add("B", "Each volume z-scored (foreground)", psnr(zg, zp, drz),
        float(ssim_map_3d(zg, zp, drz).mean()))
    g8 = np.round(g01 * 255); p8 = np.round(p01_own * 255)
    add("B", "8-bit export, range = 255", psnr(g8, p8, 255.0),
        float(ssim_map_3d(g8, p8, 255.0).mean()))

    # C  SSIM implementation (GT-min-max [0,1] for both, data range 1, full FOV)
    p01 = (pr - gt.min()) / (gt.max() - gt.min())
    p_ref = psnr(g01, p01, 1.0)
    for name, fn in [("skimage 2-D, 7×7 uniform (default)", lambda: sk2d(g01, p01, 1.0, False)),
                     ("skimage 2-D, Gaussian σ=1.5", lambda: sk2d(g01, p01, 1.0, True)),
                     ("torchmetrics 2-D, Gaussian 11", lambda: tm_ssim(g01, p01, 2)),
                     ("MONAI 2-D, Gaussian 11", lambda: monai_ssim(g01, p01, 2)),
                     ("skimage 3-D, 7³ uniform (default)",
                      lambda: float(sk_ssim(g01, p01, data_range=1.0))),
                     ("skimage 3-D, Gaussian σ=1.5", lambda: float(ssim_map_3d(g01, p01, 1.0).mean())),
                     ("torchmetrics 3-D, Gaussian 11", lambda: tm_ssim(g01, p01, 3)),
                     ("MONAI 3-D, Gaussian 11", lambda: monai_ssim(g01, p01, 3))]:
        add("C", name, p_ref, fn())

    # D  2-D vs 3-D (GT-min-max [0,1], full FOV, skimage Gaussian)
    allz = list(range(gt.shape[2]))
    brain_z = [z for z in allz if brain[:, :, z].any()]
    ax_all = per_slice_psnr(g01, p01, 1.0, 2, allz)
    ax_br = per_slice_psnr(g01, p01, 1.0, 2, brain_z)
    cap = lambda v: float(np.mean(np.minimum(v, PSNR_CAP)))
    fin = lambda v: float(np.mean(v[np.isfinite(v)]))
    add("D", "3-D volume", p_ref, float(ssim_map_3d(g01, p01, 1.0).mean()))
    add("D", f"Axial 2-D, all slices (inf→{PSNR_CAP:.0f} dB)", cap(ax_all),
        sk2d(g01, p01, 1.0, True, 2, allz))
    add("D", f"Axial 2-D, brain slices (inf→{PSNR_CAP:.0f} dB)", cap(ax_br),
        sk2d(g01, p01, 1.0, True, 2, brain_z))
    add("D", "Axial 2-D, finite-PSNR slices only", fin(ax_br),
        sk2d(g01, p01, 1.0, True, 2, [z for z in brain_z if not known[z]]))
    for axis, lab in [(0, "Sagittal"), (1, "Coronal")]:
        sl = [i for i in range(gt.shape[axis]) if np.take(brain, i, axis).any()]
        v = per_slice_psnr(g01, p01, 1.0, axis, sl)
        add("D", f"{lab} 2-D, brain slices", fin(v), sk2d(g01, p01, 1.0, True, axis, sl))

    impl = psnr_impls(g01, p01)
    return rows, impl


def main():
    out_rows, impl_rows = [], []
    for sub in SUBJECTS:
        gt = nib.load(DATA / sub / "ground_truth_flair.nii.gz").get_fdata()
        for R in RATES:
            known = nib.load(DATA / sub / f"R{R}" / "known_slice_mask.nii.gz").get_fdata()
            known_z = known.reshape(-1, known.shape[2]).max(0) > 0
            for meth, fn in METHODS.items():
                pr = nib.load(DATA / sub / f"R{R}" / fn).get_fdata()
                # sanity: retained slices are bit-exact copies (README claim)
                assert np.array_equal(gt[:, :, known_z], pr[:, :, known_z]), (sub, R, meth)
                rows, impl = evaluate(gt, pr, known_z)
                for r in rows:
                    r.update(subject=sub, R=R, method=meth)
                out_rows += rows
                impl_rows.append(dict(subject=sub, R=R, method=meth, **impl))
                print(f"{sub} R{R} {meth}: {len(rows)} protocols", flush=True)
    df = pd.DataFrame(out_rows)
    df.to_csv(HERE / "protocol_sensitivity_all.csv", index=False)
    pd.DataFrame(impl_rows).to_csv(HERE / "psnr_implementation_check.csv", index=False)
    print("wrote", HERE / "protocol_sensitivity_all.csv")


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python
"""Figure: one reconstruction, many scores.

Job of the figure: show that the PSNR/SSIM of a single, unchanged linear-interpolation
reconstruction moves by more under protocol choices than typical between-method gaps.
Rows = protocol factor (one varied at a time around the reference, marked with a ring);
columns = PSNR | SSIM. IR3C is drawn through the same protocols as a second series so the
reader can check whether the method gap is protocol-stable.

    python make_figure.py [SUBJECT] [R]     # default BraTS-GLI-00335-000 8
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import figstyle as fs  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.gridspec import GridSpec  # noqa: E402

SUB = sys.argv[1] if len(sys.argv) > 1 else "BraTS-GLI-00335-000"
R = int(sys.argv[2]) if len(sys.argv) > 2 else 8
DATA = Path(os.environ.get("PROTOCOL_DATA", HERE / "data")) / SUB

FACTORS = {"A": "Evaluation region", "B": "Intensity normalisation / data range",
           "C": "SSIM implementation", "D": "2-D (slice-averaged) vs 3-D"}
REF = {"A": "Full FOV, all slices", "B": "Raw, range = GT max−min",
       "C": "skimage 3-D, Gaussian σ=1.5", "D": "3-D volume"}
SER = [("linear", "Linear interpolation", fs.BLUE, "o"),
       ("IR3C", "IR3C", fs.VERM, "s")]


def image_strip(fig, gs_row):
    gt = nib.load(DATA / "ground_truth_flair.nii.gz").get_fdata()
    lin = nib.load(DATA / f"R{R}" / "linear_reconstruction.nii.gz").get_fdata()
    known = nib.load(DATA / f"R{R}" / "known_slice_mask.nii.gz").get_fdata()
    kz = known.reshape(-1, known.shape[2]).max(0) > 0
    brain = gt > 0
    # sagittal slice through the lesion-heavy half: the column with most brain voxels
    x = int(np.argmax(brain.sum((1, 2))))
    vmax = np.percentile(gt[brain], 99.5)
    sag = lambda v: np.rot90(v[x, :, :])          # (z up, y across)
    axs = [fig.add_subplot(gs_row[i]) for i in range(3)]
    titles = [f"Ground truth, R={R}", "Linear interp.", "|error| and regions"]
    axs[0].imshow(sag(gt), cmap="gray", vmin=0, vmax=vmax)
    axs[1].imshow(sag(lin), cmap="gray", vmin=0, vmax=vmax)
    err = np.abs(sag(lin) - sag(gt))
    axs[2].imshow(err, cmap="magma", vmin=0, vmax=np.percentile(err[err > 0], 99))
    # regions on the error panel: brain mask contour + ticks for retained slices
    axs[2].contour(sag(brain.astype(float)), levels=[0.5], colors=[fs.SKY], linewidths=0.6)
    nz = gt.shape[2]
    for z in np.where(kz)[0]:
        for a in axs[:2]:
            a.axhline(nz - 1 - z, xmin=0, xmax=0.035, color=fs.ORANGE, lw=0.9)
        axs[2].axhline(nz - 1 - z, color=fs.ORANGE, lw=0.25, alpha=0.6)
    for a, t, l in zip(axs, titles, "abc"):
        a.set_xticks([]); a.set_yticks([]); a.grid(False)
        for s in a.spines.values():
            s.set_visible(False)
        a.set_title(f"({l}) {t}", loc="left", fontsize=7.5)
    axs[2].text(0.0, -0.04, "orange: retained slices (bit-exact, error 0)   blue: brain mask",
                transform=axs[2].transAxes, ha="left", va="top", fontsize=6, color=fs.MUTED)
    axs[0].text(0.0, -0.04, "orange ticks: acquired slices", transform=axs[0].transAxes,
                ha="left", va="top", fontsize=6, color=fs.MUTED)


def dotrow(ax, d, metric, fac, show_labels, xlim=None):
    protos = list(dict.fromkeys(d["protocol"]))
    y = np.arange(len(protos))[::-1]
    lo_hi = []
    for (m, lab, col, mk) in SER:
        v = d[d.method == m].set_index("protocol").loc[protos, metric].to_numpy()
        lo_hi.append(v)
    allv = np.concatenate(lo_hi)
    if xlim is None:
        finite = allv[np.isfinite(allv)]
        # protocols that blow the axis up (int16 dtype range) are drawn off-scale
        core = finite[finite < np.median(finite) + (40 if metric == "psnr" else 1)]
        pad = (core.max() - core.min()) * 0.08 + (0.3 if metric == "psnr" else 0.004)
        xlim = (core.min() - pad, core.max() + pad)
    ax.set_xlim(*xlim)
    for yi in y:
        ax.axhline(yi, color=fs.GRID, lw=0.5, zorder=0)
    span = xlim[1] - xlim[0]
    for yi, p in zip(y, protos):
        vals = [lo_hi[k][protos.index(p)] for k in range(len(SER))]
        if all(v > xlim[1] for v in vals):
            ax.annotate("", xy=(xlim[1], yi), xytext=(xlim[1] - span * 0.06, yi),
                        arrowprops=dict(arrowstyle="-|>", color=fs.INK2, lw=0.9), annotation_clip=False)
            ax.text(xlim[1] - span * 0.075, yi, "off-scale: " + " / ".join(f"{v:.1f}" for v in vals)
                    + " dB", ha="right", va="center", fontsize=6, color=fs.INK2,
                    bbox=dict(fc="white", ec="none", pad=0.6))
    for k, (m, lab, col, mk) in enumerate(SER):
        v = lo_hi[k]
        for yi, val, p in zip(y, v, protos):
            off = 0.13 if k == 0 else -0.13
            if val > xlim[1]:
                continue
            ax.plot(val, yi + off, mk, color=col, ms=4.2, mec="white", mew=0.4, zorder=3,
                    label=lab if yi == y[0] else None)
            if p == REF[fac]:
                ax.plot(val, yi + off, "o", ms=8, mfc="none", mec=fs.INK2, mew=0.6, zorder=2)
    ax.set_yticks(y)
    ax.set_yticklabels(protos if show_labels else [], fontsize=6.6)
    ax.tick_params(axis="y", length=0)
    ax.grid(False); ax.grid(True, axis="x", color=fs.GRID, lw=0.5)
    ax.set_ylim(-0.6, len(protos) - 0.4)
    # spread of the linear reconstruction across this factor (finite values only)
    v = lo_hi[0][np.isfinite(lo_hi[0])]
    unit = "dB" if metric == "psnr" else ""
    fmt = "{:.2f}" if metric == "psnr" else "{:.3f}"
    ax.text(1.0, 1.01, ("linear range " + fmt + " " + unit).format(v.max() - v.min()).strip(),
            transform=ax.transAxes, ha="right", va="bottom", fontsize=6.3, color=fs.INK2)
    return xlim


def main():
    fs.use()
    df = pd.read_csv(HERE / "protocol_sensitivity_all.csv")
    d0 = df[(df.subject == SUB) & (df.R == R)]
    impl = pd.read_csv(HERE / "psnr_implementation_check.csv")
    imp = impl[(impl.subject == SUB) & (impl.R == R) & (impl.method == "linear")].iloc[0]
    n = {f: d0[d0.factor == f].protocol.nunique() for f in FACTORS}

    fig = plt.figure(figsize=(fs.DOUBLE, 9.0))
    heights = [2.2] + [n[f] * 0.26 + 0.35 for f in FACTORS]
    gs = GridSpec(5, 2, figure=fig, height_ratios=heights, width_ratios=[1, 1],
                  hspace=0.62, wspace=0.06, left=0.33, right=0.985, bottom=0.075)
    top = gs[0, :].subgridspec(1, 3, wspace=0.05)
    image_strip(fig, top)
    letters = iter("defghijk")
    for i, f in enumerate(FACTORS, start=1):
        d = d0[d0.factor == f]
        axp, axs = fig.add_subplot(gs[i, 0]), fig.add_subplot(gs[i, 1])
        if f == "C":
            # PSNR does not depend on the SSIM implementation -- say so with the check
            axp.set_xticks([]); axp.set_yticks(np.arange(n[f])[::-1])
            axp.set_yticklabels(list(dict.fromkeys(d.protocol))[::1], fontsize=6.6)
            axp.tick_params(axis="y", length=0); axp.grid(False)
            axp.set_ylim(-0.6, n[f] - 0.4)
            for s in ["left", "bottom"]:
                axp.spines[s].set_visible(False)
            axp.text(0.5, 0.5, "PSNR does not depend on the SSIM code.\nWith the same data range,\n"
                     "skimage / torchmetrics / MONAI PSNR:\n"
                     f"{imp.skimage:.3f} / {imp.torchmetrics:.3f} / {imp.MONAI:.3f} dB",
                     transform=axp.transAxes, ha="center", va="center", fontsize=6.6, color=fs.INK2)
        else:
            dotrow(axp, d, "psnr", f, True)
        dotrow(axs, d, "ssim", f, False)
        axp.text(-0.80, 1.10, f"({next(letters)}) {FACTORS[f]}", transform=axp.transAxes,
                 fontsize=8, fontweight="bold", ha="left", va="bottom", color=fs.INK)
        if i == len(FACTORS):
            axp.set_xlabel("PSNR (dB)"); axs.set_xlabel("SSIM")
        if i == 1:
            axs.legend(loc="lower left", bbox_to_anchor=(0.0, 1.13), ncol=2, fontsize=6.6,
                       handletextpad=0.3, borderaxespad=0)
    fig.text(0.02, 0.0, "Ring = reference protocol (raw intensities, data range = GT max−min, "
             "full FOV, 3-D, Gaussian SSIM). Each row changes one choice; the reconstruction is "
             "identical in every row.\nArrows mark off-scale values (linear / IR3C).", fontsize=6.3,
             color=fs.MUTED, ha="left", va="bottom")
    stem = HERE / "figures" / f"fig_protocol_sensitivity_{SUB}_R{R}"
    for ext in ("pdf", "png"):
        fig.savefig(f"{stem}.{ext}")
    plt.close(fig)
    print("wrote", stem)


if __name__ == "__main__":
    main()

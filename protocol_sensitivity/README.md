# Protocol sensitivity: same reconstruction, different PSNR/SSIM

This folder holds the analysis behind the protocol-sensitivity example in the review. One brain volume is reconstructed once, by linear interpolation along the slice axis, and then scored under the evaluation choices papers often leave unstated. The reconstruction never changes. Only the protocol does. IR3C is scored through the same protocols as a second method, to check whether the gap between two methods holds across protocols.

**Data:** BraTS adult glioma (BraTS-GLI) FLAIR, subjects `BraTS-GLI-00335-000` and `BraTS-GLI-00129-000`, with every R-th slice kept (R = 4 and 8).

**Reference protocol:** raw FLAIR intensities, data range = GT max − min, full field of view, all slices, 3-D, skimage Gaussian SSIM (σ = 1.5, Wang et al. 2004). Each factor changes one choice from this reference. Retained slices are checked to be bit-exact copies before scoring.

| Factor | Protocols |
|---|---|
| A region | full FOV / missing slices only / brain bounding box / brain mask (GT > 0) / brain ∩ missing |
| B normalisation | raw (GT range) / raw with int16 dtype range (skimage's inferred default) / per-volume min–max / shared 0.5–99.5 percentile clip / per-volume foreground z-score / 8-bit export |
| C SSIM code | skimage 2-D default (7×7 uniform), skimage 2-D Gaussian, torchmetrics 2-D, MONAI 2-D; skimage 3-D default, skimage 3-D Gaussian, torchmetrics 3-D, MONAI 3-D |
| D 2-D vs 3-D | 3-D volume / axial per-slice mean (infinite PSNR on retained slices capped at 100 dB; all or brain slices) / axial finite-PSNR slices only / sagittal / coronal per-slice mean |

## Main result (BraTS-GLI-00335-000, R = 8, linear interpolation)

- PSNR of the **same volume** ranges from **26.0 to 46.0 dB** across reasonable protocols (79.0 dB with the int16 dtype data range). SSIM ranges from **0.785 to 0.948** (1.000 with the dtype range).
- Region alone: −7.1 dB PSNR and −0.163 SSIM from the full FOV to the brain mask restricted to missing slices. The background is zero in both volumes and inflates the full-FOV numbers.
- Slice-averaged 2-D PSNR with capped infinities: +12.9 dB. Retained slices are copies, so their per-slice PSNR is infinite and the cap value sets the score.
- SSIM implementation: up to 0.008 (2-D vs 3-D, uniform vs Gaussian windows). torchmetrics and MONAI agree with each other but not with skimage 3-D Gaussian (0.940 vs 0.948). PSNR is identical across skimage, torchmetrics and MONAI given the same data range (`psnr_implementation_check.csv`).
- **The method gap is not stable across protocols either:** IR3C − linear ranges from +0.94 to +2.50 dB (R = 8, 00335). At R = 4 (00335), the axial 2-D all-slices protocol **reverses the ranking** (linear 57.48 vs IR3C 57.11 dB), while every 3-D protocol puts IR3C ahead by 1.4–2.8 dB.

Across all four cases (2 subjects × R = 4, 8), the PSNR range of linear interpolation within one factor, excluding int16, is 5.2–7.1 dB for region, 3.0–4.4 dB for normalisation and 14.0–21.1 dB for 2-D vs 3-D (`summary_by_factor.csv`).

![Protocol sensitivity, BraTS-GLI-00335-000, R = 8](figures/fig_protocol_sensitivity_BraTS-GLI-00335-000_R8.png)

## Files

| File | Contents |
|---|---|
| `protocol_sensitivity.py` | Scores every protocol for both subjects and both R; writes `protocol_sensitivity_all.csv` and `psnr_implementation_check.csv` (about 6 min per case on 4 CPU threads) |
| `make_figure.py [SUBJECT] [R]` | Draws `figures/fig_protocol_sensitivity_<SUBJECT>_R<R>.{pdf,png}` (default `BraTS-GLI-00335-000 8`) |
| `figstyle.py` | Shared matplotlib style used by the figure |
| `protocol_sensitivity_all.csv` | One row per subject × R × method × protocol |
| `psnr_implementation_check.csv` | PSNR from skimage, torchmetrics and MONAI on identical inputs |
| `summary_by_factor.csv` | Per-factor spread, IR3C − linear gap range and ranking flips |
| `figures/` | The figures for all four cases. `..._00335-000_R4` shows the ranking flip |

## Reproducing

The image volumes are not included (BraTS data are distributed under their own terms). Put them under `data/`, or point `PROTOCOL_DATA` at another directory, with this layout:

```
<PROTOCOL_DATA>/BraTS-GLI-00335-000/ground_truth_flair.nii.gz
<PROTOCOL_DATA>/BraTS-GLI-00335-000/R8/known_slice_mask.nii.gz
<PROTOCOL_DATA>/BraTS-GLI-00335-000/R8/linear_reconstruction.nii.gz
<PROTOCOL_DATA>/BraTS-GLI-00335-000/R8/ir3c_reconstruction.nii.gz
...  (same for R4 and for BraTS-GLI-00129-000)
```

```bash
python protocol_sensitivity.py
python make_figure.py BraTS-GLI-00335-000 8
```

Tested with Python 3.10, numpy 1.26.4, pandas 2.3.3, nibabel 5.4.2, scikit-image 0.25.2, torch 2.12.1, torchmetrics 0.11.4, MONAI 1.6.0 and matplotlib 3.7.5.

## Caveats

- Two subjects. This illustrates protocol sensitivity. It is not a benchmark.
- The int16-dtype row is a known pitfall (skimage infers the data range from the dtype for integer input). It is drawn off-scale and excluded from the "reasonable" ranges above.
- MONAI 3-D SSIM is run with oneDNN disabled, to avoid a JIT failure on aarch64 for the 11³ convolution. It matches torchmetrics 3-D to 1e-7.

# artpop-rust-mist-data

Lightweight, per-composition Zstandard-compressed [MIST v2.5](https://mist.science/) synthetic photometry files packaged for fast fetching with [`artpop-rust`](https://github.com/johnnygreco/artpop-rust).

## Why This Repository Exists

The official MIST v2.5 synthetic photometry archives on [`mist.science`](https://mist.science/model_grids.html) bundle every rotation, $[\alpha/\mathrm{Fe}]$ value, and $[\mathrm{Fe}/\mathrm{H}]$ metallicity for a photometric system into a single `.tar.xz` archive (~0.8–2.6 GB compressed, 4–24 GB uncompressed). For typical `artpop-rust` simulations and agent workflows, downloading and decompressing a full multi-gigabyte archive takes minutes even when only a small subset of compositions is needed.

This repository hosts curated, individual `.zst`-compressed MIST v2.5 isochrone files as **GitHub Release assets** (never committed to git history) alongside a SHA-256-verified `mist-v2.5-index.json` manifest so `artpop-rust data fetch` can:

- Download only the exact `[Fe/H]` / `[α/Fe]` files needed (or a full 30-file hero slice in parallel over GitHub’s CDN).
- Decompress with Zstandard in under a second instead of single-threaded XZ extraction.
- Verify both compressed wire digests and uncompressed file digests automatically.
- Fall back transparently to [`https://mist.science`](https://mist.science/model_grids.html) whenever a request needs another photometric system, `v/v_crit = 0.0`, or additional $[\alpha/\mathrm{Fe}]$ values.

## What Is Included (`v2.5-r1`)

Each file is the **unmodified** upstream MIST v2.5 `.iso.<SYSTEM>` table (all 107 standard ages, $\log_{10}(\mathrm{age/yr}) = 5.0\text{–}10.3$ in $0.05\text{ dex}$ steps), compressed individually with `zstd -19`:

- **Photometric systems:** `LSST`, `Roman`, `HST_ACS_WFC`, `JWST`, `HSC`, `UBVRIplus`
- **Rotation:** $v/v_{\mathrm{crit}} = 0.4$
- **$\alpha$-enhancement:** $[\alpha/\mathrm{Fe}] \in \{0.0, +0.4\}$
- **Metallicity:** Full 15-point MIST v2.5 $[\mathrm{Fe}/\mathrm{H}]$ grid (`-4.0, -3.5, -3.0, -2.5, -2.0` to `+0.5` in `0.25 dex` steps)

Release index URL:

```text
https://github.com/johnnygreco/artpop-rust-mist-data/releases/download/v2.5-r1/mist-v2.5-index.json
```

## Usage with `artpop-rust`

`artpop-rust` uses this release automatically for covered MIST v2.5 slices:

```bash
# Full fast-mirror slice (~160 MB, ~2–4 s)
artpop-rust data fetch --set photometric_system=Roman --set rotation=0.4 --set 'alpha_enhancements=[0.0,0.4]'

# Targeted single-scene fetch (only the exact [Fe/H] files needed, ~5–15 MB, < 1 s)
artpop-rust data fetch --set photometric_system=Roman --set rotation=0.4 --set 'alpha_enhancements=[0.4]' --set 'feh_values=[-1.5]'
```

Pass `--set source=upstream` to fetch directly from `mist.science`, or set `ARTPOP_MIST_MIRROR_URL` to point at a custom `mist-v2.5-index.json`.

## Official MIST Resources & Acknowledgments

All stellar evolution models, isochrones, and synthetic photometry hosted here are created by the **MESA Isochrones and Stellar Tracks (MIST)** project. Huge thanks to the MIST team—Aaron Dotter, Jieun Choi, Charlie Conroy, Evan Bauer, and their collaborators—for building, maintaining, and sharing such an extraordinary resource with the astrophysics community!

- **MIST Project Homepage:** <https://mist.science/>
- **Packaged Model Grids (full v2.5 & v1.2 archives, tracks, and BC tables):** <https://mist.science/model_grids.html>
- **MIST Web Interpolator (custom ages, metallicities, and extinction):** <https://mist.science/interp_isos.html>
- **MIST Resources & Documentation:** <https://mist.science/resources.html>

If you use these models in scientific work, please cite the MIST papers:

- Dotter, A. (2016), *ApJS*, 222, 8 — MESA Isochrones and Stellar Tracks (MIST) 0: Methods for the Construction of Stellar Isochrones
- Choi, J., Dotter, A., Conroy, C., Cantiello, M., Paxton, B., & Johnson, B. D. (2016), *ApJ*, 823, 102 — MIST I: Solar-scaled Models
- Dotter, A., Bauer, E., Park, M. J., Conroy, C., Milone, A., Joyce, M., & Cantiello, M. (2026), [arXiv:2602.22012](https://arxiv.org/abs/2602.22012) — MIST II: Models with $\alpha$-enhanced Chemical Composition
- Bauer, E., & Dotter, A. (2026), *ApJS*, 283, 41 — MIST III: The White Dwarf Cooling Sequence

## Building / Updating Release Assets

Pack curated `.zst` assets and `mist-v2.5-index.json` locally from extracted `MIST_v2.5_<SYSTEM>` directories, local `<SYSTEM>.txz` tarballs, or directly from `mist.science`:

```bash
python3 scripts/build_mist_mirror.py \
  --systems LSST,Roman,HST_ACS_WFC,JWST,HSC,UBVRIplus \
  --rotations 0.4 \
  --afes 0.0,0.4 \
  --download \
  --out ./dist \
  --release-tag v2.5-r1 \
  --repo johnnygreco/artpop-rust-mist-data \
  --publish
```

Or run the **Sync MIST v2.5 Mirror** workflow manually from the GitHub Actions tab (`.github/workflows/sync-mist-mirror.yml`).

## License

The packaging scripts and workflow in this repository are licensed under the [Apache License 2.0](LICENSE). MIST stellar evolution models and synthetic photometry are distributed by the [MIST project](https://mist.science/).

## Telescope reference libraries

Two independent GitHub Releases provide on-demand instrument data. Existing MIST releases and URLs are unchanged. See the [sources, credits, and limitations](REFERENCES.md) before using these data.

| Index | Contents |
| --- | --- |
| [PSFs](https://github.com/johnnygreco/artpop-rust-mist-data/releases/download/psf-v1-r1/psf-index.json) | 47 reference kernels, including 24 Roman WFI models at three focal-plane positions, ten NIRCam models, two ACS/WFC and eleven WFC3 empirical samples |
| [Filters](https://github.com/johnnygreco/artpop-rust-mist-data/releases/download/filters-v1-r1/filters-index.json) | 65 band and detector combinations with AB zero points, pivot wavelengths, effective collecting areas and provenance. The 11 Rubin and HSC records point directly to the observatories' tables. |

Use an ArtPop build with telescope support. The Rust client embeds the indexes, so selecting a filter needs no network discovery. On first use it fetches the requested data into the configured data directory and verifies compressed and decoded SHA-256 digests. Ground seeing is analytic and requires no download.

```bash
artpop-rust telescope list --set instrument=Roman_WFI
artpop-rust telescope fetch --set instrument=Roman_WFI --set 'filters=["F062","F106","F184"]' --set psfs=both
artpop-rust --offline psf build --set kind=reference --set instrument=Roman_WFI --set filter=F106
```

The PSF index gives the original FITS file and normalized detector and optional optical planes. Zstandard-compressed `.f64` arrays contain little-endian IEEE 754 values in row-major order. Shapes use [height, width]. Scales are in arcsec per detector pixel. Divide by `oversample` for the optical grid. The Rust client can fit approximate extensions at the requested sampling, with no change to the archived kernels. The mirrored filter CSV columns are `wave` in micrometers and `trans` in square meters. An AB zero point gives the magnitude for one electron per second.

### Rebuild and verify

Use a clean Python 3.14 virtual environment. The optional real-data tests use the build cache. Downloads are pinned to upstream SHA-256 digests. Review upstream changes before changing those pins and release a new tag for each revised index.

```bash
python -m pip install -r scripts/requirements-references.txt
python scripts/build_references.py --cache dist/cache --out dist
ARTPOP_ROMAN_CACHE=dist/cache/roman ARTPOP_STSCI_CACHE=dist/cache/stsci ARTPOP_CURVES_CACHE=dist/cache/curves \
  python -W error -m unittest discover -s scripts -p 'test_*.py' -v
python scripts/publish_references.py dist/psf-v1-r1
python scripts/publish_references.py dist/filters-v1-r1
```

For a new revision, pass `--library psf --psf-tag psf-v1-r2` or `--library filters --filters-tag filters-v1-r2` to the builder. To publish, add `--publish --target "$(git rev-parse HEAD)"` to the verifier after pushing the packaging commit. This creates a draft, uploads and checks its assets, then publishes it without changing which release is marked latest. Copy the resulting indexes into ArtPop's `data/` directory in a matching client update.

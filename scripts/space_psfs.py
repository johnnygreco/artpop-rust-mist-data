"""Build representative, pixel-centered PSFs from NASA/STScI library FITS files.

STScI requests credit to NASA and STScI and permits public-domain-style reuse
unless otherwise indicated (https://www.stsci.edu/copyright). No separate
restriction was found in these products. Use the references and credits below
for the scientific models. These are finite stamps for simulation, not
exposure-specific PSFs or absolute encircled-energy calibrations.
"""
from __future__ import annotations

import hashlib
import math
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from astropy.io import fits

TERMS = "https://www.stsci.edu/copyright"
HST_FILES = "https://www.stsci.edu/files/live/sites/www/files/home"
NIRCAM = ("https://jwst-docs.stsci.edu/jwst-near-infrared-camera/"
          "nircam-performance/nircam-point-spread-functions")
# Public folder https://stsci.app.box.com/v/jwst-simulated-psf-library/folder/174723156124
BOX = ("https://stsci.app.box.com/index.php?rm=box_download_shared_file"
       "&shared_name=t72skn3c5zyas4n0jkh76q88qxcr9hip&file_id=f_")


@dataclass(frozen=True)
class Camera:
    instrument: str
    detector: str
    scale: float
    filename: str
    grid_xy: tuple[int, int]  # STDPSF coordinates as written in the FITS header
    citation: str


# Interior fiducials near chip center. The lower half of each two-chip grid
# corresponds to WFC2 or UVIS2 (SCI,1). Avoid the duplicate rows at the gap.
ACS = Camera("HST_ACS_WFC", "WFC2", 0.05, "STDPSF_ACSWFC_{}_SM4.fits",
             (2168, 1024), "Anderson & King, ACS ISR 2006-01 and Anderson, ACS ISR 2022-02")
UVIS = Camera("HST_WFC3_UVIS", "UVIS2", 0.04, "PSFSTD_WFC3UV_{}.fits",
              (2048, 682), "Anderson et al., WFC3 ISR 2015-08 and Anderson, WFC3 ISR 2022-05")
IR = Camera("HST_WFC3_IR", "IR", 0.13, "PSFSTD_WFC3IR_{}.fits",
            (507, 507), "Anderson, WFC3 ISR 2016-12")

# Pin original bytes, including HST files whose headers do not identify the filter.
_HST_FILES = (
    (ACS, "F606W", "6f0438f15faa7d6abe3924cc3b43073d8e46047a27abe96fbce6d2553c70a1d4"),
    (ACS, "F814W", "d09d51358aa69f8adf85d180a3c6a8eb18d770812cd9db6f0bba5c243836c503"),
    (UVIS, "F275W", "03dd7eab6b9aa617f509e4a3f765493df2ee4a7fe09b35e8ee8d1d358339c763"),
    (UVIS, "F336W", "7055c97181b748ea0f81ef0390d3dbc78b62609b19e9921512e886b92552433c"),
    (UVIS, "F438W", "4cea9761f1395013fdc3d8132ebaee3ee94d7ae5b2c2b084cab4c59788384241"),
    (UVIS, "F555W", "b2b5dc4e4acb1513a9fbede76c65f889392f907fd4cbf01886cebdc6b584b03b"),
    (UVIS, "F606W", "9f95973f41d9dc1be1e12ac34cc0a21e210b1edd62e65f54f201b364912f8feb"),
    (UVIS, "F814W", "faf0285ad01f9f5507e7bd2b9f73408f8821461174303e5399a303ad3b80bc4e"),
    (IR, "F105W", "ffa1d22b05161a8d6414bd892e9f53175b7aead2d97d245ef46f00e336129cbb"),
    (IR, "F110W", "2f573f992cefbb3fd49e3f2575db30ea8e27619c072b22b04a420fb4f7ab4f2d"),
    (IR, "F125W", "2a3ea9c40dbe42ea9855cc04c52428f4114d916013b9d2babef8f7f3d8457763"),
    (IR, "F140W", "1140d20cc97a5de8cf646dcd07f0389bf7ba0f9c07d573d0f802f51d9998f5f8"),
    (IR, "F160W", "35d89436ea0900fd2725220a30808b54f53202cbc8ca38e43e1db7764c147a61"),
)
_NIRCAM_FILES = (
    ("F070W", "1025336165425", "d77f2dbad16a3ab9a257226e3f577329ce38922a1aedbb2ed2ba2a89490c8135"),
    ("F090W", "1025334063534", "fa5c97d26947ab9a50650da7fa0bf7874bb875f5d3a1469eb80cfdbb3cbc8679"),
    ("F115W", "1025332149199", "44450743b0a373283e75da063dad054f330e35a419935f54db174197bfcc9bc5"),
    ("F150W", "1025347215541", "7c0c806dc79c395b43c014f70667ffa5853bdb0dfd309534bc5be6fe93cf8772"),
    ("F150W2", "1025339438572", "25a1809ff76161bde8e3bc11d6bd18b2a93a3d577888543085e32c6d9e3842cc"),
    ("F200W", "1025339832742", "3b98266507af8e10157c515ae47ed3b9ec357a5d39d59e004cd780689873b2fb"),
    ("F277W", "1025332264870", "dd052a1133672cbaab4e245733850e44338186b8a4dfa7af67516f8c4b1dcfb1"),
    ("F322W2", "1025335874991", "ca606cd1ed1da4b88d32f0286266de46ced2150921c30efd7c6f403be194ccf1"),
    ("F356W", "1025335747903", "b59220c47265a6310b01b9d0c16f7a64403ffa70472e1faa2ca98790cbdf631b"),
    ("F444W", "1025337471400", "3fc5d68ac70f93e4aec491cb16f7382978c1b1647a833427e2d4025ab29b9cf1"),
)


def _download(path: Path, url: str, digest: str) -> Path:
    """Verify warm caches too. Never store an error page as a FITS file."""
    cached = path.is_file()
    if cached:
        data = path.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch for {path} from {url}")
    if not cached:
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            partial = Path(tmp) / path.name
            partial.write_bytes(data)
            partial.replace(path)
    return path


def _epsf(path: Path, camera: Camera) -> np.ndarray:
    # Read just the primary HDU. Several STScI UVIS files have a trailing
    # non-HDU block which can cause fits.open to fail inspecting extensions.
    with path.open("rb") as stream:
        hdu = fits.PrimaryHDU.readfrom(stream)
        header = hdu.header
        nx, ny = header["NXPSFS"], header["NYPSFS"]
        if hdu.data.shape != (nx * ny, 101, 101):
            raise ValueError(f"Unexpected STDPSF dimensions in {path}")
        x, y = camera.grid_xy
        col = [header[f"IPSFX{i+1:02}"] for i in range(nx)].index(x)
        row = [header[f"JPSFY{i+1:02}"] for i in range(ny)].index(y)
        # Each value already predicts the signal integrated by one pixel
        # for its offset from the star. Evaluate at integer offsets from
        # index 50 (FITS 51). Summing 4x4 would apply the pixel response twice.
        native = hdu.data[row * nx + col, 2::4, 2::4].astype(float)
    native.clip(min=0, out=native)
    if not np.isfinite(native).all() or native[12, 12] <= 0 or native.argmax() != native.size // 2:
        raise ValueError(f"Invalid or miscentered STDPSF in {path}")
    return native / native.sum()


def _bin4(image: np.ndarray) -> np.ndarray:
    n = len(image) // 4
    return image.reshape(n, 4, n, 4).sum(axis=(1, 3))


def _nircam(path: Path, band: str) -> dict:
    with fits.open(path) as hdus:
        h = hdus["OVERSAMP"].header
        optical = hdus["OVERSAMP"].data
        detector = hdus["DET_SAMP"]
        scale = detector.header["PIXELSCL"]
        if (h["INSTRUME"] != "NIRCam" or h["FILTER"] != band
                or h["DET_NAME"] not in ("NRCA1", "NRCA5") or h["DET_SAMP"] != 4
                or not math.isclose(h["PIXELSCL"] * 4, scale)
                or optical.shape not in ((1288, 1288), (636, 636))
                or not np.isfinite(optical).all() or optical.min() < 0
                or not np.allclose(_bin4(optical), detector.data, rtol=1e-10, atol=0)):
            raise ValueError(f"Unexpected WebbPSF product in {path}")

        # Keep all 159 LW pixels. For SW, crop the 322-pixel field symmetrically
        # on the optical grid (including two subpixels per side for the phase
        # change). This centers the star on a pixel without interpolation.
        start = (len(optical) - 159 * 4) // 2
        crop = optical[start:start + 636, start:start + 636].astype(float)
        retained = float(crop.sum() / optical.sum()) if start else 1.0
        if not 0.99 <= retained <= 1.0:
            raise ValueError(f"Unexpected flux loss in {path}")
        crop /= crop.sum()
        native = _bin4(crop)
        if native.argmax() != native.size // 2:
            raise ValueError(f"Miscentered WebbPSF in {path}")
        return dict(
            instrument="JWST_NIRCam", filter=band, detector=h["DET_NAME"][3:],
            kind="simulated", pixel_scale_arcsec=scale, native=native,
            oversampled=crop, oversample=4, retained_fraction=retained,
            description=(
                f"WebbPSF {h['VERSION']}, {h['DET_NAME']} ({h['DET_X']}, {h['DET_Y']}), "
                f"Castelli & Kurucz G0V, {h['OPD_FILE']}, {1000*h['JITRSIGM']:g} mas "
                "rms jitter per axis. Telescope-relative, undistorted OVERSAMP, "
                "centered 159-pixel field integrated 4x4 at pixel-center phase. "
                "Single wavefront realization, no drizzle."
            ),
            attribution="NASA and STScI, JWST NIRCam simulated PSF library",
            citation="WebbPSF, Perrin (2011, JWST-STScI-002469) and Perrin et al. (2012, 2014)",
            documentation_url=NIRCAM, terms_url=TERMS,
        )


def references(cache: Path):
    """Yield unit-sum PSFs with the library source at the geometric center.

    Asymmetric wings can make the first moment differ from the source position.
    Only NIRCam supplies optical subpixels suitable for a new pixel integration.
    """
    cache.mkdir(parents=True, exist_ok=True)
    for camera, band, digest in _HST_FILES:
        name = camera.filename.format(band)
        instrument = "acs" if camera == ACS else "wfc3"
        section = f"/hst/instrumentation/{instrument}/data-analysis/psf"
        page = "https://www.stsci.edu" + section
        url = f"{HST_FILES}{section}/_documents/{name}"
        path = _download(cache / name, url, digest)
        era = "post-SM4 " if camera == ACS else ""
        yield dict(
            instrument=camera.instrument, filter=band, detector=camera.detector,
            source_url=url, source_path=path, kind="empirical", pixel_scale_arcsec=camera.scale,
            native=_epsf(path, camera), oversampled=None, oversample=1,
            description=(
                f"STScI {era}STDPSF {camera.detector} grid (x, y) = {camera.grid_xy}. "
                "Empirical stellar ePSF, no single SED or observation-specific focus. "
                "4x grid sampled at pixel centers over 25x25 pixels, negative residuals "
                "clipped, unit sum. Nominal plate scale, no drizzle."
            ),
            attribution="NASA and STScI, HST " + instrument.upper() + " PSF library",
            citation=camera.citation, documentation_url=page, terms_url=TERMS,
        )
    for band, file_id, digest in _NIRCAM_FILES:
        name = f"PSF_NIRCam_in_flight_opd_filter_{band}.fits"
        url = BOX + file_id
        path = _download(cache / name, url, digest)
        yield dict(source_url=url, source_path=path, **_nircam(path, band))

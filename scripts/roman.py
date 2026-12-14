"""NASA GSFC K0V imaging models and WFI technical reference data, in detector coordinates."""

from pathlib import Path
import math
import hashlib
import urllib.request
import zipfile

import numpy as np
from astropy.io import fits


BASE = ("https://raw.githubusercontent.com/RomanSpaceTelescope/roman-technical-information/"
        "14a9b0c98b0da723d0f2e4c6277956183c1fdd06/roman_technical_information/data/"
        "WideFieldInstrument/Imaging/")
ZIP = "https://asd.gsfc.nasa.gov/roman/wfi_obs_perf/PSF_20221019/psf_imaging_basic_K0V.zip"
BANDS = ("F062", "F087", "F106", "F129", "F146", "F158", "F184", "F213")
DETECTORS = ("SCA02", "SCA09", "SCA18")


def download(cache, url):
    out = cache / url.rsplit("/", 1)[1]
    if not out.exists():
        cache.mkdir(parents=True, exist_ok=True)
        partial = out.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=90) as response:
            partial.write_bytes(response.read())
        partial.replace(out)
    pins = {line.split()[1]: line.split()[0]
            for line in Path(__file__).with_suffix(".sha256").read_text().splitlines()}
    if hashlib.sha256(out.read_bytes()).hexdigest() != pins[out.name]:
        raise ValueError(f"Unexpected SHA-256 for {out.name}")
    return out


def psfs(cache: Path):
    with zipfile.ZipFile(download(cache, ZIP)) as archive:
        for detector in DETECTORS:
            for band in BANDS:
                name = f"WFI_PSF_{band}_{detector}_x2048_y2048_j008mas_os8_K0V_o.fits"
                path = cache / name
                path.write_bytes(archive.read(f"psf_imaging_basic_K0V/{name}"))
                with fits.open(path, memmap=False) as hdus:
                    oversampled, native = hdus[0].data, hdus[1].data
                    if (native.shape != (63, 63) or oversampled.shape != (504, 504)
                            or not math.isclose(hdus[1].header['PIXELSCL'], 0.11)
                            or not math.isclose(hdus[0].header['PIXELSCL'], 0.01375)):
                        raise ValueError(f"Unexpected sampling in {name}")
                    np.testing.assert_allclose(oversampled.reshape(63, 8, 63, 8).sum((1, 3)),
                                               native, rtol=1e-9)
                yield dict(instrument="Roman_WFI", filter=band, detector=detector,
                           source_url=ZIP, source_path=path, kind="simulated",
                           description="NASA GSFC PSF_20221019. K0V, (2048,2048), 8 mas jitter, "
                                       "pixel center, band averaged, HDU 1 native and HDU 0 optical.",
                           pixel_scale_arcsec=0.11, native=native, oversampled=oversampled, oversample=8,
                           attribution="NASA Goddard Space Flight Center, Roman WFI",
                           documentation_url=ZIP.rsplit("/", 1)[0] + "/",
                           terms_url="https://science.data.nasa.gov/about/license")


def rows(path):
    return [line.strip() for line in path.read_text().splitlines()
            if line.strip() and not line.startswith("#")]


def curves(cache: Path):
    zp_url = BASE + "ZeroPoints/Roman_zeropoints_20240301.ecsv"
    zp = {(row[0], row[1]): float(row[3]) for line in rows(download(cache, zp_url))[1:]
          if (row := line.split())}
    def rates(relative):
        return {row[0]: float(row[1]) for line in rows(download(cache, BASE + relative))[1:]
                if (row := line.split(","))}
    zodi = rates("ZodiacalLight/zodiacal_light.ecsv")
    thermal = rates("Backgrounds/internal_thermal_backgrounds.ecsv")
    for detector in DETECTORS:
        url = BASE + f"EffectiveAreas/Roman_effarea_v8_{detector}_20240301.ecsv"
        path = download(cache, url)
        table = np.genfromtxt(rows(path), names=True, delimiter=",")
        for band in BANDS:
            zero = zp[detector.replace("SCA", "WFI"), band]
            sky = zero - 2.5 * math.log10((1.5 * zodi[band] + thermal[band]) / 0.11**2)
            yield dict(instrument="Roman_WFI", detector=detector, filter=band, source_url=url,
                       source_path=path, wavelength_nm=table["Wave"] * 1000, effective_area_m2=table[band],
                       description="Roman WFI effective area v8 and published AB zero point. "
                                   "Sky assumes 1.5 times minimum zodiacal light plus internal thermal background.",
                       zero_point_ab=zero, sky_sb_mag_arcsec2=sky, zero_point_url=zp_url,
                       attribution="Roman Space Telescope, Roman Technical Information (CC0 1.0)",
                       terms_url="https://github.com/RomanSpaceTelescope/roman-technical-information/blob/main/LICENSE.md")

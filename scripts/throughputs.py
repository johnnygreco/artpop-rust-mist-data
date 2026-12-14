"""Build photon-counting effective areas from observatory system responses.

Each record's source_path identifies the exact download, including for archives.
profile_id selects the member or trace. The effective area includes the optics,
filter and detector, and for the ground-based instruments a model atmosphere.
The AB magnitude giving one electron/s assumes the full PSF, with no gain or
aperture correction. These are representative responses for simulations.

Credit NASA/STScI, NAOJ and the Rubin Observatory LSST System Engineering team.
STScI's content policy has exceptions for third-party works. NAOJ permits web
publication with credit for solely NAOJ works. The Rubin throughputs repository
does not specify a redistribution license. Preserve provenance and check terms
before redistribution, or distribute this downloader and build locally.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import tarfile
import urllib.request
import zipfile

import numpy as np
from astropy.constants import h


NIRCAM = ("https://jwst-docs.stsci.edu/files/216457506/216457549/1/1762454236677/"
          "nircam_throughputs_4Nov2022_v5.tar.gz")
ACS = ("https://www.stsci.edu/files/live/sites/www/files/home/hst/instrumentation/acs/"
       "data-analysis/system-throughputs/_documents/data-vis/acs_wfc_wide_and_longpass_mjd60035.html")
WFC3 = ("https://www.stsci.edu/files/live/sites/www/files/home/hst/instrumentation/wfc3/"
        "performance/throughputs/_documents/")
RUBIN = "https://raw.githubusercontent.com/lsst/throughputs/v1.9.2/baseline/"
HSC = ("https://hsc.mtk.nao.ac.jp/pipedoc/pipedoc_8_e/_downloads/"
       "e9fae6cae4bdffd881aab6baf847d610/filter_FIN.tar.gz")

# An upstream calibration change should trigger a review and a new data release.
SHA256 = {
    "nircam_throughputs_4Nov2022_v5.tar.gz": "8d12dba31578d121d9a4d1ea76cb8c74c6be1de82108c9db28ac6b5459672ed5",
    "acs_wfc_wide_and_longpass_mjd60035.html": "c422781f539da3a514b68dc1254e661d8458755d813a18ac0bfe6eeeb56d31b4",
    "UVIS.zip": "573fa11667da5501801d2d4cd92f3a7686e8069b4a37bd8c80acc759dc792e8e",
    "IR.zip": "4f7417eb3dc3b4b90ad095f0dabf305e7748264ac774a88fef9424d5cf99e4e2",
    "v1.9.2_total_u.dat": "d8fb220fed913551eb1ae5744a49e145d62aa2fd97786b515f30d20e13223b37",
    "v1.9.2_total_g.dat": "f8935b3a5514e436aea45895369f568bfcc57a682852b0abe3292fd754a7094f",
    "v1.9.2_total_r.dat": "7c2e6d39c57b8d36f664caf1087320af76cd098c382ccb5214e2830096f9a311",
    "v1.9.2_total_i.dat": "ed05e3432509322d8cfb60ee4baf6b8bf1c08fa5a0f011ffee22838c325a9985",
    "v1.9.2_total_z.dat": "66f6a80ace390130e444eabaa59bb9837bbfed6b57af299b6c2cf27a53230c52",
    "v1.9.2_total_y.dat": "f10cc09307ef535c323d9af473b4c4c8dc5905cbf50f91eea1a07cbb38008a20",
    "filter_FIN.tar.gz": "d795adfc83a779a088d0efe717431ecba87b100076eb2ce4e5d50e67dbbcbc2a",
}

# Use the STSynphot area convention. Its system profiles include obscuration.
# https://stsynphot.readthedocs.io/en/stable/stsynphot/refdata.html
HST_AREA = 45238.93416 / 1e4
STSCI = dict(attribution="NASA and STScI", terms_url="https://www.stsci.edu/copyright")


def _download(cache, url):
    name = url.rsplit("/", 1)[1]
    if url.startswith(RUBIN):
        name = "v1.9.2_" + name
    path = cache / name
    if path.exists():
        data = path.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != SHA256[name]:
        raise ValueError(f"Unexpected SHA-256 for {path} from {url}")
    if not path.exists():
        cache.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        partial.write_bytes(data)
        partial.replace(path)
    return path


def _record(instrument, band, wave_nm, throughput, area, **metadata):
    wave = np.asarray(wave_nm, dtype=float)
    efficiency = np.asarray(throughput, dtype=float)
    if (wave.ndim != 1 or efficiency.shape != wave.shape or wave.size < 3
            or not np.isfinite(wave).all() or not np.isfinite(efficiency).all()
            or wave[0] <= 0 or not (np.diff(wave) > 0).all()
            or efficiency.min() < 0 or not 0 < efficiency.max() <= 1):
        raise ValueError(f"Invalid system response for {instrument} {band}")
    effective = area * efficiency
    # For constant f_nu, dN/dt = (f_nu / h) integral A_eff dλ/λ.
    # Both factors of wavelength use nm, and 3631 Jy is in SI below.
    rate = (3631e-26 / h.si.value) * np.trapezoid(effective / wave, wave)
    return dict(instrument=instrument, filter=band, wavelength_nm=wave,
                effective_area_m2=effective, collecting_area_m2=area,
                zero_point_ab=2.5 * math.log10(rate), **metadata)


def _acs_traces(path):
    # STScI publishes the numeric table as a JSON array in its interactive
    # figure. Read only that argument, never execute any of the JavaScript.
    html = path.read_text(encoding="utf-8")
    start = html.index("[", html.rindex("Plotly.newPlot("))
    traces, _ = json.JSONDecoder().raw_decode(html, start)
    return {trace["name"]: trace for trace in traces}


def references(cache: Path):
    """Yield the 41 non-Roman reference bands, reusing verified downloads."""
    # https://jwst-docs.stsci.edu/jwst-observatory-hardware/jwst-telescope
    path = _download(cache, NIRCAM)
    with tarfile.open(path) as archive:
        for band in "F070W F090W F115W F150W F150W2 F200W F277W F322W2 F356W F444W".split():
            member = f"nircam_throughputs/mean_throughputs/{band}_mean_system_throughput.txt"
            wave, response = np.loadtxt(archive.extractfile(member), skiprows=1).T
            note = ""
            if band == "F150W2":
                response = response.clip(min=0)
                note = " Two negative wing samples set to zero."
            yield _record("JWST_NIRCam", band, wave * 1000, response, 25.4,
                          source_url=NIRCAM, source_path=path, profile_id=member, **STSCI,
                          documentation_url="https://jwst-docs.stsci.edu/jwst-near-infrared-camera/"
                                            "nircam-instrumentation/nircam-filters",
                          description="NIRCam v5 (2022-11-04), detector mean including telescope "
                                      "and QE, JWST unobscured collecting area." + note)

    path = _download(cache, ACS)
    traces = _acs_traces(path)
    for band in "F435W F475W F555W F606W F625W F775W F814W F850LP".split():
        trace = traces[band]
        yield _record("HST_ACS_WFC", band, np.asarray(trace["x"]) / 10, trace["y"], HST_AREA,
                      source_url=ACS, source_path=path, profile_id=band, **STSCI,
                      documentation_url="https://www.stsci.edu/hst/instrumentation/acs/"
                                        "instrument-design/system-throughputs",
                      description="STScI ACS/WFC system throughput at MJD 60035, STSynphot area. "
                                  "Representative channel response, no separate WFC2 calibration.")

    for channel, chip, bands in (
        ("UVIS", "UVIS2", "F275W F336W F438W F475W F555W F606W F814W"),
        ("IR", "IR", "F105W F110W F125W F140W F160W"),
    ):
        url = WFC3 + channel + ".zip"
        path = _download(cache, url)
        with zipfile.ZipFile(path) as archive:
            for band in bands.split():
                member = f"wfc3_{chip}_{band}.txt".lower()
                with archive.open(member) as table:
                    wave, response = np.loadtxt(table).T
                yield _record("HST_WFC3_" + channel, band, wave / 10, response, HST_AREA,
                              source_url=url, source_path=path, profile_id=member, **STSCI,
                              documentation_url="https://www.stsci.edu/hst/instrumentation/wfc3/"
                                                "performance/throughputs",
                              description=f"WFC3 {chip} system throughput at 2009-06-26 "
                                          "(2020 calibration), STSynphot area.")

    # https://smtn-002.lsst.io/ gives the clear aperture diameter.
    for band in "ugrizy":
        name = f"total_{band}.dat"
        url = RUBIN + name
        path = _download(cache, url)
        wave, response = np.loadtxt(path).T
        yield _record("Rubin_LSST", band, wave, response, math.pi * (6.423 / 2)**2,
                      source_url=url, source_path=path, profile_id="baseline/" + name,
                      attribution="Vera C. Rubin Observatory, LSST System Engineering",
                      documentation_url="https://github.com/lsst/throughputs/tree/v1.9.2/baseline",
                      description="Rubin v1.9.2 baseline total response, triple silver mirrors, "
                                  "detector and 1.2 airmasses with aerosols, 6.423 m clear aperture.")

    # https://subarutelescope.org/Telescope/Parameters/ gives 8.2 m.
    # Vignetting is already in the profiles. Use the original r and i filters.
    path = _download(cache, HSC)
    with tarfile.open(path) as archive:
        for band in "grizy":
            member = f"filter_FIN/hsc_{band}_v2018.dat"
            wave, response = np.loadtxt(archive.extractfile(member)).T
            yield _record("Subaru_HSC", band, wave / 10, response, math.pi * (8.2 / 2)**2,
                          source_url=HSC, source_path=path, profile_id=member,
                          attribution="NAOJ (National Astronomical Observatory of Japan)",
                          terms_url="https://www.nao.ac.jp/en/terms/copyright.html",
                          documentation_url="https://hsc.mtk.nao.ac.jp/pipedoc/pipedoc_8_e/hsc_info_e/",
                          description="HSC v2018 area-weighted system response, original filters, "
                                      "8.2 m aperture. Includes 0.83 vignetting, CCD QE and "
                                      "Maunakea atmosphere at 1.2 airmasses, 1.5 mm PWV.")

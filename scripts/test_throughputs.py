"""Offline tests. Set ARTPOP_CURVES_CACHE for the 41 observatory profiles."""
import io
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    import numpy as np
    import throughputs as tp
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "astropy"}:
        raise
    raise unittest.SkipTest("Install scripts/requirements-references.txt for curve tests") from exc


class Throughputs(unittest.TestCase):
    def test_photon_integral(self):
        # A_eff = lambda / 400 m² with lambda in nm, so integral A_eff dln(lambda) = 1 m².
        row = tp._record("test", "band", [400, 440, 800], [0.5, 0.55, 1], 2.0)
        np.testing.assert_allclose(row["effective_area_m2"], [1, 1.1, 2])
        self.assertAlmostEqual(row["zero_point_ab"], 2.5 * math.log10(3631e-26 / 6.62607015e-34))

    def test_reject_invalid_samples(self):
        wave, response = [400, 500, 600], [0, 0.5, 0]
        for x, y in ((wave, [0, -0.1, 1]), (wave, [0, np.nan, 0]), (wave, [0, 0, 0]),
                     (wave, [0, 2, 0]), (wave, [0, 1]), ([400, 400, 500], response),
                     ([0, 1, 2], response), ([400, 500, np.inf], response)):
            with self.subTest(x=x, y=y), self.assertRaises(ValueError):
                tp._record("test", "band", x, y, 1)

    def test_corrupt_download_and_cache(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            path = cache / "filter_FIN.tar.gz"
            with patch("urllib.request.urlopen", return_value=io.BytesIO(b"error page")):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    tp._download(cache, tp.HSC)
                self.assertFalse(path.exists())
                path.write_bytes(b"corrupt")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    tp._download(cache, tp.HSC)

    def test_read_acs_numeric_traces(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "plot.html"
            path.write_text('Plotly.newPlot("id", [{"name":"F435W","x":[1,2,3],"y":[0,1,0]}], {})')
            self.assertEqual(tp._acs_traces(path)["F435W"]["y"], [0, 1, 0])

    @unittest.skipUnless(os.environ.get("ARTPOP_CURVES_CACHE"), "Set ARTPOP_CURVES_CACHE")
    def test_published_zero_points_and_pivots(self):
        # Independent sanity checks only. No adjustment of the curves to these values.
        # ACS Instrument Handbook Table 9.1 and STScI WFC3 photometric calibration tables
        # https://hst-docs.stsci.edu/acsihb/chapter-9-exposure-time-calculations/9-2-determining-count-rates-from-sensitivities
        # https://www.stsci.edu/hst/instrumentation/wfc3/data-analysis/photometric-calibration
        expected = {
            "HST_ACS_WFC": (0.01, dict(F435W=25.65, F475W=26.04, F555W=25.70, F606W=26.48,
                                       F625W=25.89, F775W=25.65, F814W=25.93, F850LP=24.84)),
            "HST_WFC3_UVIS": (0.01, dict(F275W=24.222, F336W=24.719, F438W=24.834,
                                         F475W=25.696, F555W=25.796, F606W=26.079, F814W=25.112)),
            "HST_WFC3_IR": (0.01, dict(F105W=26.266, F110W=26.822, F125W=26.229,
                                       F140W=26.454, F160W=25.941)),
            # STScI NRC_ZPs_1126pmap.txt, mean of detector rates for CLEAR.
            # Jy per e-/s = 1e6 * PHOTMJSR * mean_pix_sr / gain. Approximate channel
            # gains of 2.05 (SW), 1.82 (LW) e-/DN and calibration vintages differ.
            # https://jwst-docs.stsci.edu/jwst-near-infrared-camera/nircam-performance/nircam-absolute-flux-calibration-and-zeropoints
            "JWST_NIRCam": (0.13, dict(F070W=27.20, F090W=27.50, F115W=27.57, F150W=27.90,
                                       F150W2=29.29, F200W=28.08, F277W=28.00, F322W2=28.85,
                                       F356W=28.14, F444W=28.17)),
            # Ground-based zero points depend on atmosphere and instrument model.
            # https://smtn-002.lsst.io/ (1 s, gain 1)
            "Rubin_LSST": (0.10, dict(u=26.52, g=28.51, r=28.36, i=28.17, z=27.78, y=26.82)),
            # https://subarutelescope.org/Instruments/HSC/sensitivity.html (original r, i)
            "Subaru_HSC": (0.21, dict(g=28.8, r=28.8, i=28.5, z=27.5, y=27.2)),
        }
        cache = Path(os.environ["ARTPOP_CURVES_CACHE"])
        with patch("urllib.request.urlopen", side_effect=AssertionError("Incomplete cache")):
            records = list(tp.references(cache))
        self.assertCountEqual([(r["instrument"], r["filter"]) for r in records],
                              [(inst, band) for inst, (_, bands) in expected.items() for band in bands])
        for r in records:
            inst, band = r["instrument"], r["filter"]
            with self.subTest(instrument=inst, band=band):
                tolerance, zps = expected[inst]
                self.assertAlmostEqual(r["zero_point_ab"], zps[band], delta=tolerance)
                self.assertTrue(r["source_path"].is_file())
                self.assertTrue(r["source_url"].startswith("https://"))
                self.assertTrue(r["description"] and r["profile_id"] and r["attribution"])
                if inst == "HST_WFC3_UVIS":
                    self.assertIn("uvis2", r["profile_id"])
                # Scaling wavelength by a constant leaves AB ZP invariant.
                # Independently catch Angstrom/micron unit errors and mislabelled bands.
                x, a = r["wavelength_nm"], r["effective_area_m2"]
                pivot = math.sqrt(np.trapezoid(a * x, x) / np.trapezoid(a / x, x))
                if inst == "JWST_NIRCam":
                    # STScI NIRCam Filters, Table 1. In particular, F150W2 has a
                    # substantially longer pivot wavelength than the name suggests.
                    pivots = dict(F070W=705, F090W=902, F115W=1154, F150W=1501, F150W2=1672,
                                  F200W=1988, F277W=2776, F322W2=3247, F356W=3565, F444W=4402)
                    self.assertAlmostEqual(pivot, pivots[band], delta=1.0)
                    continue
                if band.startswith("F"):
                    nominal = int(band[1:4]) * (10 if inst == "HST_WFC3_IR" else 1)
                else:
                    nominal = dict(u=365, g=480, r=620, i=760, z=890, y=980)[band]
                self.assertAlmostEqual(pivot, nominal, delta=nominal * 0.08)


if __name__ == "__main__":
    unittest.main()

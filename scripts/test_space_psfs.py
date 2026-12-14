"""Offline tests. Set ARTPOP_STSCI_CACHE to also exercise the real library."""
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from astropy.io import fits
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "astropy"}:
        raise
    raise unittest.SkipTest("Install scripts/requirements-references.txt for PSF tests") from exc

import reference_cache
import space_psfs as psfs


class SpacePSFs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.fits"

    def test_corrupt_file_is_never_accepted_or_cached(self):
        digest = hashlib.sha256(b"original").hexdigest()
        with patch("urllib.request.urlopen", return_value=io.BytesIO(b"error page")):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                reference_cache.download(self.path, "https://example.org/test", digest)
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            reference_cache.download(self.path, "https://example.org/test", digest)

    def test_epsf_samples_integer_offsets_on_correct_plane(self):
        cube = np.zeros((9, 101, 101), dtype="f4")
        cube[4, 50, 50] = 3
        cube[4, 50, 54] = 1
        cube[4, 50, 46] = -0.01
        cube[4, 50, 51] = 2  # different pixel phase, never integrated
        cube[3, 50, 50] = 1  # different field position
        hdu = fits.PrimaryHDU(cube)
        hdu.header["NXPSFS"] = hdu.header["NYPSFS"] = 3
        for i, value in enumerate((0, 507, 1014), 1):
            hdu.header[f"IPSFX{i:02}"] = hdu.header[f"JPSFY{i:02}"] = value
        hdu.writeto(self.path)
        with self.path.open("ab") as stream:
            stream.write(b"\xff" * 2880)  # non-HDU tail like some UVIS files
        expected = np.zeros((25, 25))
        expected[12, 12:14] = [0.75, 0.25]
        np.testing.assert_array_equal(psfs._epsf(self.path, psfs.IR), expected)

    def test_nircam_even_detector_rephased_before_integration(self):
        optical = np.zeros((1288, 1288))
        optical[642:646, 642:646] = 1
        optical[644, 646] = 4
        optical[0, 0] = 0.01
        primary = fits.PrimaryHDU(optical)
        primary.header.update(
            EXTNAME="OVERSAMP", DET_NAME="NRCA1", DET_SAMP=4, FILTER="F090W",
            INSTRUME="NIRCam", PIXELSCL=0.0311 / 4, VERSION="test", OPD_FILE="test",
            DET_X=1024.5, DET_Y=1024.5, JITRSIGM=0.0008,
        )
        detector = fits.ImageHDU(optical.reshape(322, 4, 322, 4).sum((1, 3)), name="DET_SAMP")
        detector.header["PIXELSCL"] = 0.0311
        fits.HDUList([primary, detector]).writeto(self.path)
        row = psfs._nircam(self.path, "F090W")
        expected = np.zeros((159, 159))
        expected[79, 79:81] = [0.8, 0.2]
        np.testing.assert_allclose(row["native"], expected)
        self.assertAlmostEqual(row["retained_fraction"], 20 / 20.01)
        self.assertEqual(row["oversampled"].shape, (636, 636))
        self.assertEqual(row["detector"], "A1")
        with self.assertRaisesRegex(ValueError, "Unexpected WebbPSF"):
            psfs._nircam(self.path, "F115W")

    @unittest.skipUnless(os.getenv("ARTPOP_STSCI_CACHE"), "optional real FITS integration")
    def test_real_references(self):
        seen = set()
        for row in psfs.references(Path(os.environ["ARTPOP_STSCI_CACHE"])):
            key = (row["instrument"], row["filter"])
            with self.subTest(key=key):
                self.assertNotIn(key, seen)
                seen.add(key)
                self.assertTrue(row["source_path"].is_file())
                self.assertIn("STScI", row["attribution"])
                native = row["native"]
                self.assertTrue(np.isfinite(native).all())
                self.assertGreaterEqual(native.min(), 0)
                self.assertAlmostEqual(native.sum(), 1)
                self.assertEqual(native.argmax(), native.size // 2)
                if row["instrument"] == "JWST_NIRCam":
                    self.assertEqual(row["oversample"], 4)
                    self.assertGreater(row["retained_fraction"], 0.992)
                    optical = row["oversampled"]
                    np.testing.assert_allclose(optical.reshape(159, 4, 159, 4).sum((1, 3)), native)
                    if row["detector"] == "A5":
                        supplied = fits.getdata(row["source_path"], "DET_SAMP")
                        np.testing.assert_allclose(native, supplied / supplied.sum())
                else:
                    self.assertEqual(native.shape, (25, 25))
                    self.assertIsNone(row["oversampled"])
                    self.assertEqual(row["oversample"], 1)
        self.assertEqual(len(seen), 23)
        for instrument, bands in {
            "HST_ACS_WFC": "F606W F814W",
            "HST_WFC3_UVIS": "F606W F814W",
            "HST_WFC3_IR": "F125W F160W",
            "JWST_NIRCam": "F090W F115W F150W F200W F277W F356W F444W",
        }.items():
            for band in bands.split():
                self.assertIn((instrument, band), seen)


if __name__ == "__main__":
    unittest.main()

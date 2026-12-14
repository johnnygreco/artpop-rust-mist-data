"""Numerical and release-format tests. No network needed."""
import io
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

try:
    import numpy as np
    import zstandard
    import build_references as build
    import roman
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "astropy", "zstandard"}:
        raise
    raise unittest.SkipTest("Install scripts/requirements-references.txt for reference tests") from exc


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_bad_roman_download_does_not_poison_cache(self):
        with patch("urllib.request.urlopen", return_value=io.BytesIO(b"bad archive")):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                roman.download(self.root, roman.ZIP)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_finite_centered_f64_le(self):
        kernel = np.arange(25, dtype=float).reshape(5, 5)
        kernel[2, 2] = 100
        a = build.image_asset(self.root, "example", kernel)
        wire = (self.root / a["asset"]).read_bytes()
        self.assertEqual(a["wire_sha256"], build.sha(wire))
        raw = zstandard.ZstdDecompressor().decompress(wire)
        self.assertEqual(a["sha256"], build.sha(raw))
        self.assertEqual(a["shape"], [5, 5])
        self.assertEqual(len(raw), a["bytes"])
        np.testing.assert_array_equal(np.frombuffer(raw, "<f8"), (kernel/kernel.sum()).ravel())

    def test_bad_input_cannot_publish(self):
        for image in (np.zeros((5, 5)), np.eye(9), -np.eye(7), np.full((7, 7), np.nan)):
            with self.assertRaises(ValueError):
                build.image_asset(self.root, "bad", image)
        for name in ("../outside", "x/y", "-bad"):
            with self.assertRaises(ValueError):
                build.asset(self.root, name, b"x")
        for tag in ("v2.5-r1", "foo", "../outside", "filters-v1-r1"):
            with self.assertRaises(ValueError):
                build.build(self.root, "psf", tag, [])

    def test_survey_measurements_remain_upstream(self):
        original = self.root / "throughput.dat"
        original.write_bytes(b"example")
        row = dict(instrument="Rubin_LSST", filter="i", source_path=original,
                   source_url="https://example.org/data", wavelength_nm=[1, 2, 3],
                   effective_area_m2=[1, 2, 3], zero_point_ab=2.5*np.log10(3631e-26/6.62607015e-34*2))
        a = build.curve_entry(self.root, row)
        self.assertEqual(a["curve"]["direct_url"], row["source_url"])
        self.assertEqual(list(self.root.iterdir()), [original])
        row["zero_point_ab"] += 0.1
        with self.assertRaises(ValueError):
            build.curve_entry(self.root, row)

    @unittest.skipUnless(os.getenv("ARTPOP_ROMAN_CACHE"), "Set ARTPOP_ROMAN_CACHE")
    def test_roman_official_models(self):
        cache = Path(os.environ["ARTPOP_ROMAN_CACHE"])
        curves = list(roman.curves(cache))
        self.assertEqual(len(curves), 24)
        for row in curves:
            build.curve_entry(self.root, row)
        self.assertAlmostEqual(curves[0]["zero_point_ab"], 26.606876, places=5)
        bands = set()
        for row in roman.psfs(cache):
            bands.add((row["detector"], row["filter"]))
            self.assertEqual(row["native"].argmax(), 63*63//2)
            self.assertGreater(row["native"].sum(), 0.90)
        self.assertEqual(bands, {(row["detector"], row["filter"]) for row in curves})

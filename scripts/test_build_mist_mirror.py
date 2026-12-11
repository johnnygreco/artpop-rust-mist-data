#!/usr/bin/env python3
"""Unit tests for build_mist_mirror.py."""
from __future__ import annotations

import hashlib
import io
import json
import lzma
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_mist_mirror as bm  # noqa: E402


def synth_mist_v2_5(system: str, feh: float, afe: float, rot: float) -> str:
    return (
        "# MIST version number  = 2.5\n"
        "# MESA revision number =    11701\n"
        f"# photometric system   = {system} (AB)\n"
        "# --------------------------------------------------------------------------------------\n"
        "#  Yinit        Zinit   [Fe/H]   [a/Fe]  v/vcrit\n"
        f"# 0.2582  7.07035E-03  {feh:7.2f}  {afe:7.2f}  {rot:6.2f}\n"
        "# --------------------------------------------------------------------------------------\n"
        "# number of isochrones =   1\n"
        "# extinction:   Av, Rv =  0.000 0.000\n"
        "# --------------------------------------------------------------------------------------\n"
        "# number of EEPs, cols = 2 14\n"
        "# 1 2 3 4 5 6 7 8 9 10 11 12 13 14\n"
        f"# EEP log10_isochrone_age_yr initial_mass star_mass log_Teff log_R log_g log_L [Fe/H]_init [Fe/H] {system}_g {system}_r {system}_i phase\n"
        f"200 10.0 0.5 0.5 3.7 0.0 4.5 0.0 {feh} {feh} 5.0 4.5 4.2 0\n"
        f"201 10.0 0.8 0.8 3.8 0.1 4.4 0.2 {feh} {feh} 4.0 3.6 3.3 0\n"
    )


class TestBuildMistMirror(unittest.TestCase):
    def test_parse_filename_and_header(self) -> None:
        self.assertEqual(
            bm.parse_v2_5_filename("feh_m150_afe_p4_vvcrit0.4_full.iso.Roman"),
            (-1.5, 0.4, 0.4, "Roman"),
        )
        self.assertEqual(
            bm.parse_v2_5_filename("feh_p000_afe_m2_vvcrit0.0_full.iso.HST_ACS_WFC"),
            (0.0, -0.2, 0.0, "HST_ACS_WFC"),
        )
        self.assertIsNone(bm.parse_v2_5_filename("README.txt"))

        hdr = bm.parse_mist_header(synth_mist_v2_5("Roman", -1.5, 0.4, 0.4).encode())
        self.assertEqual(hdr["mist_version"], "2.5")
        self.assertEqual(hdr["feh"], -1.5)
        self.assertEqual(hdr["afe"], 0.4)
        self.assertEqual(hdr["rotation"], 0.4)
        self.assertEqual(hdr["num_ages"], 1)

    def test_pack_from_txz_and_merge_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp = root / "in"
            inp.mkdir()
            out = root / "out"

            # 1. Build a synthetic Roman.txz containing rot=0.0 (should be filtered out) and rot=0.4.
            txz_path = inp / "Roman.txz"
            raw_keep = synth_mist_v2_5("Roman", -1.5, 0.4, 0.4).encode()
            raw_skip = synth_mist_v2_5("Roman", -1.5, 0.4, 0.0).encode()
            with lzma.open(txz_path, "wb") as xz_f, tarfile.open(fileobj=xz_f, mode="w") as tf:
                for name, payload in [
                    ("feh_m150_afe_p4_vvcrit0.4_full.iso.Roman", raw_keep),
                    ("feh_m150_afe_p4_vvcrit0.0_full.iso.Roman", raw_skip),
                ]:
                    ti = tarfile.TarInfo(name=name)
                    ti.size = len(payload)
                    tf.addfile(ti, io.BytesIO(payload))

            rc = bm.main(
                [
                    "--systems", "Roman",
                    "--rotations", "0.4",
                    "--afes", "0.0,0.4",
                    "--input-dir", str(inp),
                    "--out", str(out),
                    "--zstd-level", "3",
                ]
            )
            self.assertEqual(rc, 0)
            idx_path = out / "mist-v2.5-index.json"
            idx = json.loads(idx_path.read_text())
            self.assertEqual(list(idx["systems"].keys()), ["Roman"])
            files = idx["systems"]["Roman"]["files"]
            self.assertEqual(len(files), 1)
            f0 = files[0]
            self.assertEqual(f0["name"], "feh_m150_afe_p4_vvcrit0.4_full.iso.Roman")
            self.assertEqual(f0["sha256"], hashlib.sha256(raw_keep).hexdigest())

            # Verify zstd asset decompresses byte-identically.
            zst_path = out / "assets" / f0["asset"]
            decompressed = subprocess.run(["zstd", "-dc", str(zst_path)], capture_output=True, check=True).stdout
            self.assertEqual(decompressed, raw_keep)

            # 2. Pack an extracted LSST directory and merge into the existing index.
            lsst_dir = inp / "MIST_v2.5_LSST"
            lsst_dir.mkdir()
            lsst_raw = synth_mist_v2_5("LSST", 0.0, 0.0, 0.4).encode()
            (lsst_dir / "feh_p000_afe_p0_vvcrit0.4_full.iso.LSST").write_bytes(lsst_raw)
            rc2 = bm.main(
                [
                    "--systems", "LSST",
                    "--rotations", "0.4",
                    "--afes", "0.0,0.4",
                    "--input-dir", str(inp),
                    "--merge-index", str(idx_path),
                    "--out", str(out),
                    "--zstd-level", "3",
                ]
            )
            self.assertEqual(rc2, 0)
            idx2 = json.loads(idx_path.read_text())
            self.assertEqual(sorted(idx2["systems"].keys()), ["LSST", "Roman"])
            self.assertEqual(len(idx2["systems"]["LSST"]["files"]), 1)
            self.assertEqual(len(idx2["systems"]["Roman"]["files"]), 1)

            # 3. Merging into a different release tag must fail loudly (M6).
            with self.assertRaises(ValueError):
                bm.build_index(
                    bm.DEFAULT_REPO,
                    "v2.5-r2",
                    {"LSST": idx2["systems"]["LSST"]["files"]},
                    existing_index=idx2,
                )

    def test_header_mismatch_rejected_without_leaking_part_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            assets = root / "assets"
            # Filename says feh=-1.50, header says feh=-1.00.
            bad_feh = synth_mist_v2_5("Roman", -1.0, 0.4, 0.4).encode()
            dest = assets / "feh_m150_afe_p4_vvcrit0.4_full.iso.Roman.zst"
            with self.assertRaises(ValueError):
                bm.compress_stream_to_zst(io.BytesIO(bad_feh), dest, "feh_m150_afe_p4_vvcrit0.4_full.iso.Roman", "Roman", 3)
            self.assertFalse(dest.exists())
            self.assertEqual(list(assets.glob("*.part")), [])

            # Header says LSST, filename says Roman.
            bad_sys = synth_mist_v2_5("LSST", -1.5, 0.4, 0.4).encode()
            with self.assertRaises(ValueError):
                bm.compress_stream_to_zst(io.BytesIO(bad_sys), dest, "feh_m150_afe_p4_vvcrit0.4_full.iso.Roman", "Roman", 3)
            self.assertEqual(list(assets.glob("*.part")), [])

    def test_publish_uploads_assets_before_index(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            asset = out / "a.zst"
            asset.write_bytes(b"zst")
            (out / "SHA256SUMS.txt").write_text("abc  a.zst\n")
            (out / "mist-v2.5-index.json").write_text("{}\n")

            calls: list[list[str]] = []

            def fake_run(cmd: list[str], **kwargs: object) -> mock.MagicMock:
                calls.append(cmd)
                res = mock.MagicMock()
                res.returncode = 0
                return res

            with mock.patch("shutil.which", return_value="/usr/bin/gh"), mock.patch("subprocess.run", side_effect=fake_run):
                bm.publish_release("owner/repo", "v2.5-r1", out, [asset])

            upload_args = [c[-1] for c in calls if "upload" in c]
            self.assertEqual([Path(p).name for p in upload_args], ["a.zst", "SHA256SUMS.txt", "mist-v2.5-index.json"])


if __name__ == "__main__":
    unittest.main()

"""Build reproducible, independently versioned instrument libraries for ArtPop.

Run with the dependencies in scripts/requirements-references.txt. No publishing
occurs here. The resulting indexes are also embedded in the Rust client.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil

import numpy as np
import zstandard as zstd

import roman


def sha(data):
    return hashlib.sha256(data).hexdigest()


def asset(out, name, data):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]+", name):
        raise ValueError(f"Unsafe release asset name {name!r}")
    wire = zstd.ZstdCompressor(level=9, write_checksum=True).compress(data)
    path = out / (name + ".zst")
    if path.exists() and path.read_bytes() != wire:
        raise ValueError(f"Asset collision for {path}")
    path.write_bytes(wire)
    return dict(asset=path.name, bytes=len(data), sha256=sha(data),
                wire_bytes=len(wire), wire_sha256=sha(wire))


def image_asset(out, name, image):
    a = np.asarray(image, dtype="<f8", order="C")
    if (a.ndim != 2 or min(a.shape) < 3 or max(a.shape) > 4096
            or not np.all(np.isfinite(a)) or np.min(a) < 0):
        raise ValueError(f"Invalid PSF plane for {name}")
    total = float(a.sum())
    if total <= 0 or not math.isfinite(total):
        raise ValueError(f"Invalid flux in {name}")
    peak = np.unravel_index(a.argmax(), a.shape)
    if any(abs(x - (side - 1) / 2) > 1 for x, side in zip(peak, a.shape)):
        raise ValueError(f"Off-center peak in {name}")
    payload = (a / total).astype("<f8", copy=False).tobytes()
    return dict(**asset(out, name + ".f64", payload), shape=list(a.shape), input_sum=total)


def psf_entry(out, record):
    row = record.copy()
    name = "{instrument}-{detector}-{filter}".format(**row)
    original = row.pop("source_path")
    row["original"] = asset(out, name + ".fits", original.read_bytes())
    row["source_filename"] = original.name
    row["native"] = image_asset(out, name + "-native", row["native"])
    if row["oversampled"] is not None:
        row["oversampled"] = image_asset(out, name + "-optical", row["oversampled"])
    elif row["oversample"] != 1:
        raise ValueError(f"Missing oversampled data for {name}")
    if not 0 < row["pixel_scale_arcsec"] < 10 or row["oversample"] < 1:
        raise ValueError(f"Invalid sampling for {name}")
    return row


def curve_entry(out, record):
    row = record.copy()
    row.setdefault("detector", "")
    source = row.pop("source_path")
    row["source_sha256"] = sha(source.read_bytes())
    name = "-".join(filter(None, (row['instrument'], row['detector'], row['filter'])))
    wave, area = (np.asarray(row.pop(key), dtype=float) for key in ("wavelength_nm", "effective_area_m2"))
    if (wave.ndim != 1 or wave.shape != area.shape or wave.size < 3 or np.min(area) < 0
            or not np.isfinite(area).all() or not np.isfinite(wave).all() or not (np.diff(wave) > 0).all()
            or wave[0] <= 0 or area.max() <= 0):
        raise ValueError(f"Invalid filter coordinates for {name}")
    rate = (3631e-26 / 6.62607015e-34) * np.trapezoid(area / wave, wave)
    if not abs(2.5 * math.log10(rate) - row["zero_point_ab"]) < 0.005:
        raise ValueError(f"AB zero point inconsistent with area integral for {name}")
    # Match the existing field_galaxies.py and fetch_roman_kit.py micrometer CSV convention.
    payload = "wave,trans\n" + "".join(f"{x/1000:.14g},{y:.14g}\n" for x, y in zip(wave, area))
    # Preserve provenance without redistributing the ground surveys' tables.
    # The client reads the pinned public files on explicit curve requests.
    if row["instrument"] in ("Rubin_LSST", "Subaru_HSC"):
        size = source.stat().st_size
        row["curve"] = dict(asset=source.name, direct_url=row["source_url"], bytes=size,
                            wire_bytes=size, sha256=row["source_sha256"], wire_sha256=row["source_sha256"])
    else:
        row["curve"] = asset(out, name + ".csv", payload.encode("ascii"))
    row["pivot_nm"] = math.sqrt(np.trapezoid(area * wave, wave) / np.trapezoid(area / wave, wave))
    return row


def build(output, library, tag, records):
    if not re.fullmatch(library + r"-v[0-9]+-r[0-9]+", tag):
        raise ValueError(f"Invalid {library} version {tag!r}")
    out = output / tag
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(f"Build into a fresh directory, {out} is nonempty")
    make = psf_entry if library == "psf" else curve_entry
    entries = []
    keys = set()
    for record in records:
        key = record["instrument"], record["filter"], record.get("detector", "")
        if key in keys:
            raise ValueError(f"Duplicate record {key}")
        keys.add(key)
        entries.append(make(out, record))
    if not entries:
        raise ValueError(f"No records for {tag}")
    entries.sort(key=lambda row: (row["instrument"], row["filter"], row["detector"]))
    index = dict(schema_version=1, release=tag, entries=entries)
    path = out / (library + "-index.json")
    path.write_text(json.dumps(index, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    shutil.copyfile(Path(__file__).parent.parent / "REFERENCES.md", out / "REFERENCES.md")
    sums = "".join(f"{sha(p.read_bytes())}  {p.name}\n" for p in sorted(out.iterdir()))
    (out / "SHA256SUMS").write_text(sums, encoding="ascii")
    print(f"{tag}: {len(entries)} records, {path} sha256={sha(path.read_bytes())}", flush=True)
    return path


def main():
    import itertools
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("dist/cache"))
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--library", choices=["psf", "filters", "both"], default="both")
    parser.add_argument("--psf-tag", default="psf-v1-r1")
    parser.add_argument("--filters-tag", default="filters-v1-r1")
    args = parser.parse_args()
    if args.library in ("psf", "both"):
        import space_psfs
        build(args.out, "psf", args.psf_tag, itertools.chain(
            roman.psfs(args.cache / "roman"), space_psfs.references(args.cache / "stsci")))
    if args.library in ("filters", "both"):
        import throughputs
        build(args.out, "filters", args.filters_tag, itertools.chain(
            roman.curves(args.cache / "roman"), throughputs.references(args.cache / "curves")))


if __name__ == "__main__":
    main()

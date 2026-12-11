#!/usr/bin/env python3
"""Package curated MIST v2.5 isochrone files as individual .zst GitHub Release assets.

Ingests any combination of:
  - local extracted `MIST_v2.5_<SYSTEM>` directories (or raw `feh_*_full.iso.<SYSTEM>` files),
  - local `<SYSTEM>.txz` tarballs, and/or
  - live streaming downloads from `https://mist.science/data/tarballs_v2.5/isos/<SYSTEM>.txz` (`--download`).

Outputs:
  - `<out>/assets/<filename>.zst` (standard zstd, compatible with pure-Rust `ruzstd`)
  - `<out>/mist-v2.5-index.json` (deterministic pinned SHA-256 index)
  - `<out>/SHA256SUMS.txt`

Zero third-party Python dependencies (uses stdlib + `zstd` CLI; `xz`/`tar` optional for faster `.txz` streaming).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, BinaryIO

DEFAULT_UPSTREAM_BASE = "https://mist.science/data/tarballs_v2.5/isos"
DEFAULT_REPO = "johnnygreco/artpop-rust-mist-data"
DEFAULT_RELEASE_TAG = "v2.5-r1"
DEFAULT_SYSTEMS = ["LSST", "Roman", "HST_ACS_WFC", "JWST", "HSC", "UBVRIplus"]
DEFAULT_ROTATIONS = [0.4]
DEFAULT_AFES = [0.0, 0.4]
OFFICIAL_V2_5_FEH = [
    -4.0, -3.5, -3.0, -2.5,
    -2.0, -1.75, -1.5, -1.25, -1.0, -0.75, -0.5, -0.25, 0.0, 0.25, 0.5,
]

FILENAME_RE = re.compile(
    r"^feh_(?P<fsign>[mp])(?P<fcode>\d{3})_afe_(?P<asign>[mp])(?P<acode>\d)_vvcrit(?P<rot>\d+\.\d+)_full\.iso\.(?P<sys>[A-Za-z0-9_]+)$"
)


def parse_v2_5_filename(name: str) -> tuple[float, float, float, str] | None:
    m = FILENAME_RE.match(name)
    if not m:
        return None
    feh = (-1.0 if m.group("fsign") == "m" else 1.0) * int(m.group("fcode")) / 100.0
    afe = (-1.0 if m.group("asign") == "m" else 1.0) * int(m.group("acode")) / 10.0
    rot = float(m.group("rot"))
    if feh == 0.0:
        feh = 0.0
    if afe == 0.0:
        afe = 0.0
    return (feh, afe, rot, m.group("sys"))


def parse_mist_header(head_bytes: bytes) -> dict[str, Any]:
    text = head_bytes.decode("utf-8", errors="strict")
    lines = text.splitlines()[:10]
    if len(lines) < 10 or not lines[0].startswith("# MIST version number"):
        raise ValueError("Missing '# MIST version number' header")
    version = lines[0].split("=", 1)[1].strip()
    psys = lines[2].split("=", 1)[1].strip()
    abun_toks = lines[5].lstrip("#").split()
    if len(abun_toks) != 5:
        raise ValueError(f"Unexpected abundance line: {lines[5]!r}")
    feh = float(abun_toks[2])
    afe = float(abun_toks[3])
    rot = float(abun_toks[4])
    num_ages = int(lines[7].split()[-1])
    return {
        "mist_version": version,
        "photometric_system": psys,
        "feh": 0.0 if feh == 0.0 else feh,
        "afe": 0.0 if afe == 0.0 else afe,
        "rotation": rot,
        "num_ages": num_ages,
    }


def matches_filter(
    feh: float,
    afe: float,
    rot: float,
    rotations: list[float],
    afes: list[float],
    fehs: list[float] | None,
) -> bool:
    if not any(abs(rot - r) < 1e-6 for r in rotations):
        return False
    if not any(abs(afe - a) < 1e-6 for a in afes):
        return False
    if fehs is not None and not any(abs(feh - f) < 1e-6 for f in fehs):
        return False
    return True


def sha256_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def header_matches_system(header_psys: str, system: str) -> bool:
    hp = header_psys.lower()
    sys_l = system.lower()
    if hp.startswith(sys_l) or sys_l in hp:
        return True
    aliases = {
        "HST_ACS_WFC": ("acs/wfc",),
        "HST_ACS_HRC": ("acs/hrc",),
        "HST_WFC3": ("wfc3",),
        "HST_WFPC2": ("wfpc2",),
        "UBVRIplus": ("ubv", "2mass"),
        "CFHTugriz": ("cfht",),
        "SDSSugriz": ("sdss",),
        "WashDDOuvby": ("washington", "ddo51"),
        "SPITZER": ("spitzer", "irac"),
        "SPLUS": ("splus", "s-plus"),
        "PanSTARRS": ("panstarrs", "pan-starrs"),
        "IPHAS": ("iphas",),
        "NIRISS": ("niriss",),
    }
    return any(tok in hp for tok in aliases.get(system, ()))


def compress_stream_to_zst(
    reader: BinaryIO,
    dest_zst: Path,
    fname: str,
    expected_system: str,
    zstd_level: int,
) -> dict[str, Any]:
    """Stream uncompressed MIST bytes -> zstd CLI -> dest_zst while hashing & validating."""
    zstd_bin = shutil.which("zstd")
    if not zstd_bin:
        raise RuntimeError("`zstd` CLI not found in PATH; install zstd (e.g. `apt install zstd` or `brew install zstd`).")

    dest_zst.parent.mkdir(parents=True, exist_ok=True)
    tmp_zst = dest_zst.with_suffix(dest_zst.suffix + ".part")
    # Standard zstd (no --long) keeps window <= 8 MiB for low-memory pure-Rust ruzstd decoding.
    cmd = [zstd_bin, f"-{zstd_level}", "-T0", "-q", "--force", "-o", str(tmp_zst)]
    raw_hash = hashlib.sha256()
    raw_bytes = 0
    head_buf = bytearray()
    try:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            assert proc.stdin is not None
            try:
                while True:
                    chunk = reader.read(1 << 20)
                    if not chunk:
                        break
                    if len(head_buf) < 4096:
                        head_buf.extend(chunk[: 4096 - len(head_buf)])
                    raw_hash.update(chunk)
                    raw_bytes += len(chunk)
                    proc.stdin.write(chunk)
                proc.stdin.close()
                stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
                rc = proc.wait()
                if rc != 0:
                    raise RuntimeError(f"zstd failed for {fname} (rc={rc}): {stderr.strip()}")
            except Exception:
                proc.kill()
                proc.wait()
                raise

        hdr = parse_mist_header(bytes(head_buf))
        if not hdr["mist_version"].startswith("2.5"):
            raise ValueError(f"{fname}: expected MIST version 2.5, got {hdr['mist_version']!r}")
        if not header_matches_system(hdr["photometric_system"], expected_system):
            raise ValueError(
                f"{fname}: header photometric system {hdr['photometric_system']!r} does not match {expected_system!r}"
            )

        parsed = parse_v2_5_filename(fname)
        if parsed is None:
            raise ValueError(f"{fname}: invalid MIST v2.5 filename")
        feh, afe, rot, file_sys = parsed
        if file_sys.lower() != expected_system.lower():
            raise ValueError(f"{fname}: system {file_sys!r} != expected {expected_system!r}")
        if (
            abs(hdr["feh"] - feh) > 1e-4
            or abs(hdr["afe"] - afe) > 1e-4
            or abs(hdr["rotation"] - rot) > 1e-4
        ):
            raise ValueError(
                f"{fname}: header values (feh={hdr['feh']}, afe={hdr['afe']}, rot={hdr['rotation']}) "
                f"disagree with filename (feh={feh}, afe={afe}, rot={rot})"
            )

        comp_sha, comp_bytes = sha256_file(tmp_zst)
        os.replace(tmp_zst, dest_zst)
    except Exception:
        tmp_zst.unlink(missing_ok=True)
        raise
    return {
        "name": fname,
        "asset": dest_zst.name,
        "feh": feh,
        "afe": afe,
        "rotation": rot,
        "num_ages": hdr["num_ages"],
        "compressed_bytes": comp_bytes,
        "compressed_sha256": comp_sha,
        "bytes": raw_bytes,
        "sha256": raw_hash.hexdigest(),
    }


def ingest_directory(
    directory: Path,
    system: str,
    assets_dir: Path,
    rotations: list[float],
    afes: list[float],
    fehs: list[float] | None,
    zstd_level: int,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for child in sorted(directory.iterdir()):
        if not child.is_file():
            continue
        parsed = parse_v2_5_filename(child.name)
        if not parsed:
            continue
        feh, afe, rot, file_sys = parsed
        if file_sys.lower() != system.lower():
            continue
        if not matches_filter(feh, afe, rot, rotations, afes, fehs):
            continue
        dest_zst = assets_dir / f"{child.name}.zst"
        print(f"  [pack] {child.name} -> {dest_zst.name}", file=sys.stderr, flush=True)
        with child.open("rb") as f:
            entries.append(compress_stream_to_zst(f, dest_zst, child.name, system, zstd_level))
    return entries


def ingest_txz_stream(
    txz_source: Path | str,
    system: str,
    assets_dir: Path,
    rotations: list[float],
    afes: list[float],
    fehs: list[float] | None,
    zstd_level: int,
) -> list[dict[str, Any]]:
    """Stream-extract matching MIST v2.5 files from a local `.txz` path or HTTP URL."""
    entries: list[dict[str, Any]] = []
    xz_bin = shutil.which("xz")

    def process_tar_fileobj(raw_tar_stream: BinaryIO) -> None:
        with tarfile.open(fileobj=raw_tar_stream, mode="r|") as tf:
            for member in tf:
                if not member.isfile():
                    continue
                fname = os.path.basename(member.name)
                parsed = parse_v2_5_filename(fname)
                if not parsed:
                    continue
                feh, afe, rot, file_sys = parsed
                if file_sys.lower() != system.lower():
                    continue
                if not matches_filter(feh, afe, rot, rotations, afes, fehs):
                    continue
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                dest_zst = assets_dir / f"{fname}.zst"
                print(
                    f"  [pack] {fname} ({member.size / (1024 * 1024):.1f} MiB) -> {dest_zst.name}",
                    file=sys.stderr,
                    flush=True,
                )
                entries.append(compress_stream_to_zst(extracted, dest_zst, fname, system, zstd_level))

    if isinstance(txz_source, Path):
        if xz_bin:
            with subprocess.Popen([xz_bin, "-dc", "-T0", str(txz_source)], stdout=subprocess.PIPE) as proc:
                assert proc.stdout is not None
                try:
                    process_tar_fileobj(proc.stdout)
                    # Drain trailing zero-block padding so xz finishes cleanly without SIGPIPE.
                    while proc.stdout.read(1 << 20):
                        pass
                except Exception:
                    proc.kill()
                    proc.wait()
                    raise
                finally:
                    proc.stdout.close()
                rc = proc.wait()
                if rc != 0:
                    raise RuntimeError(f"xz -dc failed on {txz_source} (rc={rc})")
        else:
            with lzma.open(txz_source, "rb") as dec:
                process_tar_fileobj(dec)
    else:
        url = txz_source
        print(f"[download] streaming {url} ...", file=sys.stderr, flush=True)
        req = urllib.request.Request(url, headers={"User-Agent": "artpop-rust-mist-mirror/1"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            if xz_bin:
                # Stream HTTP directly into `xz -dc -T0` to avoid storing 1-2.6 GiB on disk.
                with subprocess.Popen(
                    [xz_bin, "-dc", "-T0"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                ) as proc:
                    assert proc.stdin is not None and proc.stdout is not None

                    import threading

                    pump_err: list[BaseException] = []

                    def pump() -> None:
                        try:
                            while True:
                                chunk = resp.read(1 << 20)
                                if not chunk:
                                    break
                                proc.stdin.write(chunk)
                        except BaseException as exc:  # noqa: BLE001
                            pump_err.append(exc)
                        finally:
                            try:
                                proc.stdin.close()
                            except OSError:
                                pass

                    t = threading.Thread(target=pump, daemon=True)
                    t.start()
                    try:
                        process_tar_fileobj(proc.stdout)
                        # Drain trailing zero-block padding so xz finishes cleanly without SIGPIPE.
                        while proc.stdout.read(1 << 20):
                            pass
                    except Exception:
                        proc.kill()
                        raise
                    finally:
                        proc.stdout.close()
                        t.join()
                        rc = proc.wait()
                    if pump_err:
                        raise pump_err[0]
                    if rc != 0:
                        raise RuntimeError(f"xz -dc failed while streaming {url} (rc={rc})")
            else:
                with lzma.LZMAFile(resp, "rb") as dec:
                    process_tar_fileobj(dec)

    return entries


def load_existing_index(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def build_index(
    repo: str,
    release_tag: str,
    systems_map: dict[str, list[dict[str, Any]]],
    existing_index: dict[str, Any] | None = None,
) -> dict[str, Any]:
    target_base = f"https://github.com/{repo}/releases/download/{release_tag}"
    merged_systems: dict[str, dict[str, Any]] = {}
    if existing_index and isinstance(existing_index.get("systems"), dict):
        old_repo = existing_index.get("repo")
        old_tag = existing_index.get("release_tag")
        old_base = existing_index.get("asset_base_url")
        if (old_repo and old_repo != repo) or (old_tag and old_tag != release_tag) or (old_base and old_base != target_base):
            raise ValueError(
                f"Cannot --merge-index from {old_repo}@{old_tag} ({old_base}) into {repo}@{release_tag} ({target_base}); "
                f"merged entries would point to assets missing from {release_tag}."
            )
        for sys_name, sys_obj in existing_index["systems"].items():
            by_name = {f["name"]: f for f in sys_obj.get("files", [])}
            merged_systems[sys_name] = by_name

    for sys_name, files in systems_map.items():
        bucket = merged_systems.setdefault(sys_name, {})
        for f in files:
            bucket[f["name"]] = f

    out_systems: dict[str, Any] = {}
    for sys_name in sorted(merged_systems):
        files_sorted = sorted(merged_systems[sys_name].values(), key=lambda x: x["name"])
        rots = sorted({round(f["rotation"], 4) for f in files_sorted})
        afes = sorted({round(f["afe"], 4) for f in files_sorted})
        fehs = sorted({round(f["feh"], 4) for f in files_sorted})
        out_systems[sys_name] = {
            "rotations": rots,
            "alpha_enhancements": afes,
            "feh_values": fehs,
            "compressed_bytes": sum(f["compressed_bytes"] for f in files_sorted),
            "bytes": sum(f["bytes"] for f in files_sorted),
            "files": files_sorted,
        }

    return {
        "schema_version": "1",
        "mist_version": "2.5",
        "repo": repo,
        "release_tag": release_tag,
        "asset_base_url": f"https://github.com/{repo}/releases/download/{release_tag}",
        "upstream_url": DEFAULT_UPSTREAM_BASE,
        "systems": out_systems,
    }


def write_checksums(out_dir: Path, index: dict[str, Any]) -> Path:
    lines: list[str] = []
    idx_path = out_dir / "mist-v2.5-index.json"
    idx_sha, _ = sha256_file(idx_path)
    lines.append(f"{idx_sha}  mist-v2.5-index.json")
    for sys_name in sorted(index["systems"]):
        for f in index["systems"][sys_name]["files"]:
            lines.append(f"{f['compressed_sha256']}  {f['asset']}")
    sums_path = out_dir / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sums_path


def publish_release(repo: str, release_tag: str, out_dir: Path, asset_paths: list[Path]) -> None:
    gh = shutil.which("gh")
    if not gh:
        raise RuntimeError("`gh` CLI not found in PATH.")
    check = subprocess.run([gh, "release", "view", release_tag, "--repo", repo], capture_output=True)
    if check.returncode != 0:
        notes = (
            f"Curated MIST v2.5 per-composition Zstandard-compressed synthetic photometry assets "
            f"for fast fetching with `artpop-rust`.\n\n"
            f"All models originate from the MIST project (https://mist.science/)."
        )
        subprocess.run(
            [
                gh,
                "release",
                "create",
                release_tag,
                "--repo",
                repo,
                "--title",
                f"MIST v2.5 Fast Photometry Mirror ({release_tag})",
                "--notes",
                notes,
            ],
            check=True,
        )
    # Upload assets FIRST in batches, then SHA256SUMS.txt, then mist-v2.5-index.json LAST
    # so the published index never points to assets that have not finished uploading.
    batch_size = 20
    for i in range(0, len(asset_paths), batch_size):
        batch = [str(p) for p in asset_paths[i : i + batch_size]]
        print(
            f"[publish] uploading {len(batch)} assets ({i + 1}..{i + len(batch)} of {len(asset_paths)})...",
            file=sys.stderr,
            flush=True,
        )
        subprocess.run(
            [gh, "release", "upload", release_tag, "--repo", repo, "--clobber", *batch],
            check=True,
        )
    for meta_file in (out_dir / "SHA256SUMS.txt", out_dir / "mist-v2.5-index.json"):
        print(f"[publish] uploading {meta_file.name}...", file=sys.stderr, flush=True)
        subprocess.run(
            [gh, "release", "upload", release_tag, "--repo", repo, "--clobber", str(meta_file)],
            check=True,
        )


def parse_csv_floats(raw: str) -> list[float]:
    return [float(tok.strip()) for tok in raw.split(",") if tok.strip()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Package MIST v2.5 per-composition .zst mirror assets and index.")
    ap.add_argument("--systems", default=",".join(DEFAULT_SYSTEMS), help="Comma-separated MIST v2.5 photometric systems.")
    ap.add_argument("--rotations", default="0.4", help="Comma-separated v/vcrit values (default: 0.4).")
    ap.add_argument("--afes", default="0.0,0.4", help="Comma-separated [a/Fe] values (default: 0.0,0.4).")
    ap.add_argument("--fehs", default="", help="Optional comma-separated [Fe/H] subset (default: all 15 v2.5 grid values).")
    ap.add_argument("--input-dir", type=Path, default=None, help="Directory with local MIST_v2.5_<SYS>/ dirs or <SYS>.txz tarballs.")
    ap.add_argument("--download", action="store_true", help="Stream missing systems directly from --upstream-base.")
    ap.add_argument("--upstream-base", default=DEFAULT_UPSTREAM_BASE, help="Upstream MIST v2.5 tarball directory URL.")
    ap.add_argument("--out", type=Path, required=True, help="Output directory for assets/ and mist-v2.5-index.json.")
    ap.add_argument("--merge-index", type=Path, default=None, help="Existing mist-v2.5-index.json to merge new systems into.")
    ap.add_argument("--repo", default=DEFAULT_REPO, help="Target GitHub repository (owner/name).")
    ap.add_argument("--release-tag", default=DEFAULT_RELEASE_TAG, help="Target GitHub Release tag.")
    ap.add_argument("--zstd-level", type=int, default=19, help="zstd compression level (1..19, default: 19).")
    ap.add_argument("--publish", action="store_true", help="Upload built assets and index via `gh release upload --clobber`.")
    args = ap.parse_args(argv)

    systems = [s.strip() for s in args.systems.split(",") if s.strip()]
    rotations = parse_csv_floats(args.rotations)
    afes = parse_csv_floats(args.afes)
    fehs = parse_csv_floats(args.fehs) if args.fehs.strip() else None

    assets_dir = args.out / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    systems_map: dict[str, list[dict[str, Any]]] = {}
    new_asset_paths: list[Path] = []

    for sys_name in systems:
        print(f"=== System: {sys_name} ===", file=sys.stderr, flush=True)
        found: list[dict[str, Any]] = []
        if args.input_dir is not None:
            dir_cand = args.input_dir / f"MIST_v2.5_{sys_name}"
            txz_cand = args.input_dir / f"{sys_name}.txz"
            if dir_cand.is_dir():
                found = ingest_directory(dir_cand, sys_name, assets_dir, rotations, afes, fehs, args.zstd_level)
            elif txz_cand.is_file():
                found = ingest_txz_stream(txz_cand, sys_name, assets_dir, rotations, afes, fehs, args.zstd_level)
            elif args.input_dir.is_dir():
                found = ingest_directory(args.input_dir, sys_name, assets_dir, rotations, afes, fehs, args.zstd_level)

        if not found and args.download:
            url = f"{args.upstream_base.rstrip('/')}/{sys_name}.txz"
            found = ingest_txz_stream(url, sys_name, assets_dir, rotations, afes, fehs, args.zstd_level)

        if not found:
            raise RuntimeError(
                f"No matching MIST v2.5 files found for system '{sys_name}' "
                f"(checked --input-dir={args.input_dir}, --download={args.download})."
            )
        systems_map[sys_name] = found
        new_asset_paths.extend(assets_dir / f["asset"] for f in found)

    existing = load_existing_index(args.merge_index)
    index = build_index(args.repo, args.release_tag, systems_map, existing_index=existing)
    index_path = args.out / "mist-v2.5-index.json"
    index_path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    sums_path = write_checksums(args.out, index)

    total_comp = sum(s["compressed_bytes"] for s in index["systems"].values())
    total_raw = sum(s["bytes"] for s in index["systems"].values())
    total_files = sum(len(s["files"]) for s in index["systems"].values())
    print(
        f"[done] wrote {index_path} and {sums_path}: "
        f"{len(index['systems'])} systems, {total_files} files, "
        f"{total_comp / (1024 * 1024):.1f} MiB compressed ({total_raw / (1024 * 1024):.1f} MiB raw).",
        file=sys.stderr,
        flush=True,
    )

    if args.publish:
        publish_release(args.repo, args.release_tag, args.out, new_asset_paths)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Verify a reference library and publish it as a new, non-latest GitHub Release."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

import zstandard as zstd


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify(folder):
    tag = folder.name
    if not re.fullmatch(r"(psf|filters)-v[0-9]+-r[0-9]+", tag):
        raise ValueError("Expected a versioned PSF or filter release directory")
    table = folder / (tag.split("-")[0] + "-index.json")
    index = json.loads(table.read_text())
    if index["release"] != tag or index["schema_version"] != 1 or not index["entries"]:
        raise ValueError("Invalid release index")
    files = {table.name, "REFERENCES.md"}
    for entry in index["entries"]:
        keys = ["curve"] if tag.startswith("filters-") else ["original", "native"]
        if entry.get("oversampled"):
            keys.append("oversampled")
        for key in keys:
            ref = entry[key]
            if ref.get("direct_url"):
                if key != "curve" or ref["sha256"] != entry["source_sha256"]:
                    raise ValueError("Invalid upstream reference")
                continue
            name = ref["asset"]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]+\.zst", name):
                raise ValueError("Invalid asset name")
            files.add(name)
            compressed = (folder / name).read_bytes()
            if len(compressed) != ref["wire_bytes"] or digest(compressed) != ref["wire_sha256"]:
                raise ValueError(f"Incorrect compressed bytes for {name}")
            data = zstd.ZstdDecompressor().decompress(compressed)
            if len(data) != ref["bytes"] or digest(data) != ref["sha256"]:
                raise ValueError(f"Incorrect payload for {name}")
    expected = {name: digest((folder / name).read_bytes()) for name in sorted(files)}
    sums = "".join(f"{value}  {name}\n" for name, value in expected.items())
    if sums != (folder / "SHA256SUMS").read_text():
        raise ValueError("Incorrect or unexpected files in SHA256SUMS")
    expected["SHA256SUMS"] = digest(sums.encode("ascii"))
    return expected


def publish(folder, repo, target, expected):
    tag = folder.name
    title = "Reference PSFs" if tag.startswith("psf-") else "Effective areas and AB zero points"
    if not re.fullmatch(r"[0-9a-f]{40}", target):
        raise ValueError("Supply the full published git commit of the packaging code")
    # Only create a new release. A failure leaves an unpublished draft for inspection.
    subprocess.run(["gh", "release", "create", tag, "--repo", repo, "--draft", "--latest=false",
                    "--title", f"ArtPop {title} ({tag})", "--target", target,
                    "--notes-file", str(folder / "REFERENCES.md")], check=True)
    names = list(expected)
    for i in range(0, len(names), 12):
        subprocess.run(["gh", "release", "upload", tag, "--repo", repo,
                        *(str(folder / name) for name in names[i:i+12])], check=True)
        print(f"Uploaded {min(i+12, len(names))}/{len(names)} assets", flush=True)
    remote = json.loads(subprocess.check_output(
        ["gh", "release", "view", tag, "--repo", repo, "--json", "isDraft,apiUrl"]))
    if not remote["isDraft"]:
        raise ValueError("Refusing to change a public release")
    api = remote["apiUrl"] + "/assets?per_page=100"
    by_name = {}
    for page in range(1, len(expected) // 100 + 2):
        items = json.loads(subprocess.check_output(["gh", "api", f"{api}&page={page}"]))
        by_name.update({a["name"]: a for a in items})
        if len(items) < 100:
            break
    if set(by_name) != set(expected):
        raise ValueError("Unexpected asset list in draft")
    for name, sha in expected.items():
        item = by_name[name]
        if item["size"] != (folder / name).stat().st_size or item["state"] != "uploaded":
            raise ValueError(f"Incomplete remote asset {name}")
        if item.get("digest") != "sha256:" + sha:
            raise ValueError(f"Incorrect GitHub SHA-256 for {name}")
    subprocess.run(["gh", "release", "edit", tag, "--repo", repo,
                    "--draft=false", "--latest=false", "--target", target], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--repo", default="johnnygreco/artpop-rust-mist-data")
    parser.add_argument("--target", help="Full commit SHA in the data repository")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    checked = verify(args.directory)
    print(f"Verified {len(checked)} files", flush=True)
    if args.publish:
        if not args.target:
            parser.error("--target is required for publication")
        publish(args.directory, args.repo, args.target, checked)

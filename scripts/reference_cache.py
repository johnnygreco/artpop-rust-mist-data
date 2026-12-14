"""Cache the pinned upstream inputs used to build instrument libraries."""
import hashlib
from pathlib import Path
import shutil
import tempfile
import urllib.request


def download(path: Path, url: str, digest: str) -> Path:
    def verify(candidate):
        with candidate.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"SHA-256 mismatch for {path} from {url}")

    if path.is_file():
        verify(path)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            partial = Path(tmp) / path.name
            with urllib.request.urlopen(url, timeout=120) as response, partial.open("wb") as out:
                shutil.copyfileobj(response, out)
            verify(partial)
            partial.replace(path)
    return path

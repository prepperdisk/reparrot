"""Local manual store for on-device mode.

Files are keyed by a hash of their source URL, so a document shared by many models
(e.g. a tire warranty guide) is stored once: <storage_dir>/<ab>/<sha256>.pdf
"""
import hashlib
import os
import tempfile
import threading
import urllib.parse
from pathlib import Path

import requests

USER_AGENT = "Mozilla/5.0 (compatible; reparrot/1.0)"


class FetchError(Exception):
    pass


class UploadError(Exception):
    pass


class ManualStore:
    def __init__(self, root: Path, max_bytes: int, timeout_s: float):
        self.root = root
        self.max_bytes = max_bytes
        self.timeout_s = timeout_s
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._http = requests.Session()
        self._http.headers["User-Agent"] = USER_AGENT

    def path_for(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode()).hexdigest()
        ext = Path(urllib.parse.urlparse(url).path).suffix.lower()
        if not ext or len(ext) > 6:
            ext = ".bin"
        return self.root / digest[:2] / f"{digest}{ext}"

    def upload_path(self, sha256: str) -> Path:
        return self.root / "uploads" / f"{sha256}.pdf"

    def save_upload(self, stream) -> tuple[str, int]:
        """Store an owner-uploaded PDF from a file-like stream. Returns (sha256, size).
        Same checks as downloads: PDF header, size limit, atomic write; identical files are kept once."""
        folder = self.root / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, suffix=".part")
        digest, size, first = hashlib.sha256(), 0, b""
        try:
            with os.fdopen(fd, "wb") as out:
                while chunk := stream.read(1 << 16):
                    if not first:
                        first = chunk[:5]
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise UploadError(f"That file is larger than {self.max_bytes // 2**20} MB.")
                    digest.update(chunk)
                    out.write(chunk)
            if first != b"%PDF-":
                raise UploadError("That file isn't a PDF.")
            sha = digest.hexdigest()
            dest = self.upload_path(sha)
            if dest.is_file():
                os.unlink(tmp)
            else:
                os.replace(tmp, dest)
            return sha, size
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def has(self, url: str) -> bool:
        return self.path_for(url).is_file()

    def _lock(self, url: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(url, threading.Lock())

    def fetch(self, url: str) -> Path:
        """Return the local path for url, downloading it first if needed."""
        dest = self.path_for(url)
        if dest.is_file():
            return dest
        with self._lock(url):  # one download per file even if it's opened twice at once
            if dest.is_file():
                return dest
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix=".part")
            try:
                with os.fdopen(fd, "wb") as out, \
                        self._http.get(url, stream=True, timeout=(15, self.timeout_s)) as r:
                    r.raise_for_status()
                    size = 0
                    first = b""
                    for chunk in r.iter_content(1 << 16):
                        if not first:
                            first = chunk[:5]
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise FetchError(f"file is larger than {self.max_bytes // 2**20} MB")
                        out.write(chunk)
                if dest.suffix == ".pdf" and first != b"%PDF-":
                    raise FetchError("the publisher returned something that isn't a PDF")
                os.replace(tmp, dest)  # atomic: a half-downloaded file is never served
                return dest
            except requests.RequestException as e:
                raise FetchError(f"couldn't download from {urllib.parse.urlparse(url).netloc}: {e}") from e
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)

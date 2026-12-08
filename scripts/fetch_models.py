"""Download the waifu2x photo model used by the optional "upscale before typesetting" step (app/upscale.py).

Usage:  .venv/Scripts/python scripts/fetch_models.py

The model comes from nagadomi/nunif (MIT; its README says the repository contains the waifu2x pretrained
models). The release zip is ~700 MB, so only the one member is read with HTTP range requests.
The file is checked against a pinned SHA-256. Files that already exist with the right hash are skipped.
models/waifu2x/LICENSE.txt is committed; the .onnx file is not (see .gitignore).
"""
from __future__ import annotations

import hashlib
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = {
    "models/waifu2x/swin_unet_photo_noise1_scale2x.onnx": (
        "https://github.com/nagadomi/nunif/releases/download/0.0.0/waifu2x_onnx_models_20250502.zip",
        "onnx_models/swin_unet/photo/noise1_scale2x.onnx",
        "f95749e3fed3ad01628d9aad4f3b61ca4b1dc6c0651c43ff69b60ab45d1c9034",
    ),
}


class _RangeFile(io.RawIOBase):
    """Read-only seekable file over HTTP range requests (enough for zipfile to read one member)."""

    def __init__(self, url: str):
        head = urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=120)
        self.url, self.size, self.pos = head.geturl(), int(head.headers["Content-Length"]), 0

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def readinto(self, b):
        if self.pos >= self.size:
            return 0
        end = min(self.pos + len(b), self.size) - 1
        req = urllib.request.Request(self.url, headers={"Range": f"bytes={self.pos}-{end}"})
        data = urllib.request.urlopen(req, timeout=120).read()
        b[:len(data)] = data
        self.pos += len(data)
        return len(data)


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    for rel, (url, member, digest) in MODELS.items():
        dest = ROOT / rel
        if dest.exists() and sha256(dest) == digest:
            print(f"  skip  {rel}")
            continue
        print(f"  get   {rel}")
        with zipfile.ZipFile(io.BufferedReader(_RangeFile(url), buffer_size=1 << 20)) as z:
            data = z.read(member)
        if hashlib.sha256(data).hexdigest() != digest:
            print(f"  FAIL  {rel}: SHA-256 mismatch", file=sys.stderr)
            return 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())

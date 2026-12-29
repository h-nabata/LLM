"""Validate the distribution without a Git checkout or third-party packages."""

from hashlib import sha256
from pathlib import Path


def verify():
    root = Path(__file__).resolve().parent
    lines = (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    for line in lines:
        want, name = line.split("  ", 1)
        path = root / name
        if not path.resolve().is_relative_to(root) or sha256(path.read_bytes()).hexdigest() != want:
            raise ValueError("Checksum mismatch: " + name)
    print(f"Verified {len(lines)} files")


if __name__ == "__main__":
    verify()

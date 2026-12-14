#!/usr/bin/env python3
"""Pack CamDeck and the built server into dist/camdeck-<version>-linux.tar.gz.

Run tools/build_server.py first. An optional argument is the expected version, such as the one in a tag.
"""
import hashlib
import re
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ("camdeck", "build/server/scrcpy-server", "build/server/version", "install.py", "README.md", "LICENSE",
         "server/LICENSE")


def version(root=ROOT):
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    return re.search(r'^version = "(.+)"$', text, re.MULTILINE).group(1)


def anonymous(member):
    """Leave out caches and the name of the account that packed the archive."""
    if "__pycache__" in member.name:
        return None
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    return member


def main(expected=None, root=ROOT):
    number = version(root)
    if expected and expected != number:
        print(f"pyproject.toml says {number}, not {expected}.", file=sys.stderr)
        return 1
    missing = [name for name in FILES if not (root / name).exists()]
    if missing:
        print(f"Missing: {', '.join(missing)}. Run tools/build_server.py first.", file=sys.stderr)
        return 1
    name = f"camdeck-{number}"
    archive = root / "dist" / f"{name}-linux.tar.gz"
    archive.parent.mkdir(exist_ok=True)
    with tarfile.open(archive, "w:gz") as target:
        for item in FILES:
            target.add(root / item, f"{name}/{item}", filter=anonymous)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (archive.parent / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    print(f"Wrote {archive}")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))

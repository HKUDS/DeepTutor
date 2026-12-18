"""Package and smoke-test a native, relocatable Manim release component."""

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlretrieve

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from deeptutor.services.manim_install import FORMAT, PUBLIC_KEY, prepare_runtime, target

TINYTEX_VERSION = "2026.12.04"
NOTO = "https://raw.githubusercontent.com/notofonts/noto-cjk/Sans2.004/Sans"


def build(prefix: Path, output: Path) -> None:
    edition = target()
    tex_asset = {
        "linux-x64": "linux-x86_64",
        "linux-arm64": "linux-arm64",
        "macos-x64": "darwin",
        "macos-arm64": "darwin",
        "windows-x64": "windows",
    }[edition]
    tex_asset = f"TinyTeX-1-{tex_asset}-v{TINYTEX_VERSION}"
    windows = os.name == "nt"
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        source = directory / (tex_asset + (".exe" if windows else ".tar.xz"))
        urlretrieve(
            f"https://github.com/rstudio/tinytex-releases/releases/download/v{TINYTEX_VERSION}/{source.name}",
            source,
        )
        tex = directory / "tex"
        tex.mkdir()
        if windows:
            subprocess.run([str(source), "-y", f"-o{tex}"], check=True)
        else:
            with tarfile.open(source) as archive:
                archive.extractall(tex, filter="data")
        distribution = next(path for path in tex.iterdir() if (path / "texmf-dist").is_dir())
        tex_bin = next(path for path in (distribution / "bin").iterdir() if path.is_dir())
        tlmgr = tex_bin / ("tlmgr.bat" if windows else "tlmgr")
        subprocess.run(
            [
                str(tlmgr),
                "--repository",
                "https://ctan.math.illinois.edu/systems/texlive/tlnet",
                "install",
                "standalone",
                "preview",
                "dvisvgm",
                "amsmath",
                "amsfonts",
                "babel-english",
            ],
            env={**os.environ, "PATH": str(tex_bin) + os.pathsep + os.environ.get("PATH", "")},
            check=True,
        )
        shutil.move(distribution, prefix / "tex")

        fonts = prefix / "manim-fonts"
        fonts.mkdir()
        urlretrieve(
            f"{NOTO}/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf",
            fonts / "NotoSansCJKsc-Regular.otf",
        )
        urlretrieve(NOTO.rsplit("/", 1)[0] + "/LICENSE", fonts / "OFL.txt")
        (prefix / "manim-fonts.conf").write_text(
            '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd">'
            '<fontconfig><dir prefix="relative">manim-fonts</dir>'
            '<cachedir prefix="xdg">fontconfig</cachedir></fontconfig>',
            encoding="utf-8",
        )
        output.mkdir(parents=True, exist_ok=True)
        stem = output / f"deeptutor-manim-{edition}"
        artifact = stem.with_suffix(".tar.gz")
        subprocess.run(
            ["conda-pack", "--prefix", str(prefix), "--output", str(artifact)], check=True
        )
        smoke(artifact)


def smoke(artifact: Path) -> None:
    with tempfile.TemporaryDirectory() as scratch:
        relocated = Path(scratch) / "relocated runtime"
        relocated.mkdir()
        with tarfile.open(artifact) as archive:
            archive.extractall(relocated, filter="data")
        prepare_runtime(relocated)


def sign(artifact: Path, manifest: Path, edition: str) -> None:
    from cryptography.hazmat.primitives.serialization import (
        Encoding,
        PublicFormat,
        load_pem_private_key,
    )

    secret = os.environ.get("OPEN_DEEPTUTOR_SIGNING_KEY", "").strip()
    if not secret:
        if os.environ.get("PUBLISH") == "true":
            raise RuntimeError("Missing renderer release signing key")
        return
    key = load_pem_private_key(secret.encode(), password=None)
    if (
        base64.b64encode(
            key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        )
        != PUBLIC_KEY
    ):
        raise RuntimeError("Renderer signing key does not match the bundled release key")
    with artifact.open("rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
    payload = json.dumps(
        {
            "target": edition,
            "format": FORMAT,
            "size": artifact.stat().st_size,
            "sha256": digest,
        }
    ).encode()
    manifest.write_text(
        json.dumps(
            {
                "payload": base64.b64encode(payload).decode(),
                "signature": base64.b64encode(key.sign(payload)).decode(),
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    if sys.argv[1] == "--smoke":
        smoke(Path(sys.argv[2]).resolve())
    elif sys.argv[1] == "--sign":
        edition = target()
        stem = Path(sys.argv[2]) / f"deeptutor-manim-{edition}"
        sign(stem.with_suffix(".tar.gz"), stem.with_suffix(".json"), edition)
    else:
        build(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())

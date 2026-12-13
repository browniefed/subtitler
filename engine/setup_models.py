"""Download only the requested public weights and verify before activation."""

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path

HOME = Path.home() / "Library/Application Support/Subtitler"
MODELS = HOME / "models"
WEIGHTS = {
    "ggml-base.bin": (
        "ggerganov/whisper.cpp",
        "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe",
    ),
    "ggml-large-v3-q5_0.bin": (
        "ggerganov/whisper.cpp",
        "d75795ecff3f83b5faa89d1900604ad8c780abd5739fae406de19f23ecd98ad1",
    ),
    "ggml-silero-v6.2.0.bin": (
        "ggml-org/whisper-vad",
        "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987",
    ),
}


def digest(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def install(progress):
    MODELS.mkdir(exist_ok=True, parents=True)
    for name, (repo, sha) in WEIGHTS.items():
        dest = MODELS / name
        progress(f"Checking {name}")
        if dest.exists() and digest(dest) == sha:
            continue
        progress(f"Downloading {name} from Hugging Face…")
        with tempfile.TemporaryDirectory(dir=MODELS) as work:
            tmp = Path(work) / name
            subprocess.run(
                [
                    "/usr/bin/curl",
                    "-q",
                    "--fail",
                    "--silent",
                    "--location",
                    "--proto",
                    "=https",
                    "--retry",
                    "2",
                    "--max-time",
                    "3600",
                    "-o",
                    str(tmp),
                    f"https://huggingface.co/{repo}/resolve/main/{name}",
                ],
                check=True,
            )
            if digest(tmp) != sha:
                raise ValueError(f"Checksum failed for {name}")
            if dest.exists():
                backup = dest.with_suffix(".previous-" + Path(work).name)
                os.link(dest, backup)
            os.replace(str(tmp), dest)

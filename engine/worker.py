"""Line-delimited JSON service for the Swift app. Accept paths on stdin."""

import json
import os
import re
import shutil
import signal
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import scanner
import setup_models
import translate
from setup_models import HOME


def emit(**kwargs):
    print(json.dumps(kwargs), flush=True)


def progress(text):
    emit(progress=text)


def validate(root, path):
    if not (
        path.is_relative_to(root)
        and path.resolve() == path
        and path.is_file()
        and path.stat().st_dev == root.stat().st_dev
        and path.suffix.lower() in scanner.VIDEO
    ):
        raise ValueError("File moved or unavailable. Scan again.")


def generate(db, root, path, track, language, plan=False):
    validate(root, path)
    st = path.stat()
    row = db.execute(
        "SELECT meta FROM cache WHERE path=? AND size=? AND mtime=?",
        (str(path), st.st_size, st.st_mtime_ns),
    ).fetchone()
    if not row or json.loads(row[0])[0] == "Covered":
        raise ValueError("Selection changed or already subtitled. Scan again.")
    for sibling in path.parent.iterdir():
        stem = sibling.stem.casefold()
        key = path.stem.casefold()
        if sibling != path and sibling.suffix.lower() in scanner.VIDEO and stem == key:
            raise ValueError("Ambiguous subtitle filename")
        if sibling.suffix.lower() in scanner.SUB and (stem == key or stem.startswith(key + ".")):
            labels = re.split(r"[. (_-]", stem[len(key) :])
            if stem == key or scanner.EN.intersection(labels):
                raise ValueError("Subtitle already exists. Scan again.")
    meta = json.loads(row[0])
    count = 1 if meta[0] == "Audio" else int(meta[1].split()[0]) if "audio tracks" in meta[1] else 0
    if track is None and count != 1:
        raise ValueError("Check the audio tracks and choose one explicitly.")
    if not 0 <= (track or 0) < count:
        raise ValueError(f"Invalid audio track. Available tracks: {count}")
    if plan:
        return path.with_suffix(".en.srt")
    args = SimpleNamespace(track=track or 0, language=language, no_vad=False)
    return translate.translate(path, args, progress=progress)


def main():
    os.umask(0o077)
    mode = sys.argv[1]
    if mode == "models":
        setup_models.install(progress)
        emit(done="Model checks complete")
        return
    root = Path(sys.argv[2]).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Choose a readable folder")
    for tool in ["ffmpeg", "ffprobe"] + ([] if mode == "tags" else ["whisper-cli"]):
        if not shutil.which(tool):
            raise ValueError(f"Missing {tool}. See Setup.")
    if mode != "tags" and not all(
        (setup_models.MODELS / k).is_file() for k in setup_models.WEIGHTS
    ):
        raise ValueError("Choose Setup to download the models first.")
    HOME.mkdir(parents=True, exist_ok=True)
    if mode in ("tags", "detect"):
        db = sqlite3.connect(HOME / "library.sqlite")
        try:
            scanner.scan(root, db, mode == "detect", lambda row: emit(**row))
        finally:
            db.commit()
            db.close()
        return
    data = json.load(sys.stdin)
    paths = [Path(x) for x in data["paths"]]
    track = data["track"] - 1 if data["track"] else None
    if mode == "audit":
        import audit

        audit.audit(root, paths, track)
        return
    if mode != "generate":
        raise ValueError("Unknown operation")
    db = sqlite3.connect((HOME / "library.sqlite").as_uri() + "?mode=ro", uri=True)
    failed = 0
    for i, path in enumerate(paths, 1):
        progress(f"{i} of {len(paths)} · {path.name}")
        try:
            result = generate(db, root, path, track, data["language"])
            if not result.startswith("Saved "):
                failed += 1
            emit(result=result, path=str(path))
        except Exception as exc:
            failed += 1
            emit(result=str(exc), path=str(path))
    emit(done=f"Saved {len(paths) - failed} of {len(paths)} subtitles · {failed} skipped or failed")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        emit(error=str(exc))
        sys.exit(1)

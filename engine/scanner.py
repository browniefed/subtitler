"""Read-only library inspection. The only persistent scan output is the local SQLite cache."""

import json
import os
import re
import stat
import subprocess
from collections import Counter
from pathlib import Path

from setup_models import HOME

VIDEO = set(
    [
        ".mp4",
        ".mkv",
        ".mov",
        ".m4v",
        ".avi",
        ".webm",
        ".mpg",
        ".mpeg",
        ".ts",
        ".mts",
        ".m2ts",
        ".vob",
        ".wmv",
        ".flv",
        ".ogv",
        ".3gp",
        ".asf",
        ".divx",
        ".mxf",
    ]
)
SUB = set([".srt", ".ass", ".ssa", ".sub", ".vtt", ".idx", ".sup", ".smi", ".ttml"])
EN = {"en", "eng", "english"}
UNKNOWN = {"", "und", "unk", "mul", "zxx", "unknown"}


def tag(stream):
    return re.split("[-_]", stream.get("tags", {}).get("language", "").lower())[0]


def probe(path):
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-show_entries",
        "format=duration:stream=codec_type:stream_tags=language:stream_disposition=forced,comment",
        "-of",
        "json",
        path,
    ]
    data = json.loads(subprocess.check_output(cmd, timeout=25, stderr=subprocess.DEVNULL))
    tracks = data.get("streams", [])
    if not any(s["codec_type"] == "video" for s in tracks):
        return "Review", "No video stream", 0
    for s in tracks:
        if (
            s["codec_type"] == "subtitle"
            and tag(s) in EN
            and not any(s.get("disposition", {}).get(k) for k in ("forced", "comment"))
        ):
            return "Covered", "Embedded English subtitles", 0
    audio = [s for s in tracks if s["codec_type"] == "audio"]
    if len(audio) != 1:
        return "Review", f"{len(audio)} audio tracks · check preferred track", 0
    return "Audio", tag(audio[0]), float(data["format"].get("duration", 0))


def sample(path, start):
    pcm = subprocess.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-ss",
            str(start),
            "-i",
            path,
            "-t",
            "25",
            "-map",
            "0:a:0",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-f",
            "wav",
            "pipe:1",
        ],
        timeout=35,
        stderr=subprocess.DEVNULL,
    )
    model = HOME / "models"
    p = subprocess.run(
        [
            "whisper-cli",
            "-m",
            model / "ggml-base.bin",
            "-dl",
            "-l",
            "auto",
            "--vad",
            "-vm",
            model / "ggml-silero-v6.2.0.bin",
            "-f",
            "-",
        ],
        input=pcm,
        capture_output=True,
        timeout=40,
        check=True,
    )
    log = (p.stderr + p.stdout).decode(errors="replace")
    speech = re.search(r"duration of speech segments: ([0-9.]+)", log)
    match = re.search(r"auto-detected language: (\w+) .p = ([0-9.]+)", log)
    if speech and float(speech[1]) >= 4 and match and float(match[2]) >= 0.90:
        return match[1]
    return None


def assess(path, tagged, seconds):
    if seconds < 55:
        return "Review", "Too short for two samples"
    votes = []
    for frac in (0.18, 0.70, 0.45, 0.9):
        start = round((seconds - 25) * frac, 2)
        if any(abs(t - start) < 25 for t, _ in votes):
            continue
        lang = sample(path, start)
        votes.append((start, lang))
        strong = [v for _, v in votes if v]
        if len(set(strong)) > 1:
            return "Review", "Mixed speech · " + ", ".join(strong)
        if len(strong) >= 2:
            if tagged not in UNKNOWN and (tagged in EN) != (lang == "en"):
                return "Review", f"Tag {tagged} conflicts with speech {lang}"
            return ("English" if lang == "en" else "Candidates"), f"{lang} · two matching samples"
    return "Review", "Insufficient clear speech"


def catalog(root, only=None):
    device = root.stat().st_dev

    def fail(err):
        raise err

    for folder, dirs, names in os.walk(root, onerror=fail):
        base = Path(folder)
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".")
            and not d.lower().endswith((".app", ".photoslibrary", ".backupdb"))
            and not (base / d).is_symlink()
            and (base / d).stat().st_dev == device
        )
        if only:
            dirs.clear()
        subs = {}
        videos = []
        for name in sorted(names):
            if name.startswith("."):
                continue
            path = base / name
            ext = path.suffix.lower()
            if ext in SUB:
                parts = path.stem.casefold().split(".")
                for i in range(1, len(parts) + 1):
                    suffix = parts[i:]
                    if not suffix or any(re.split("[-_ (]", x)[0] in EN for x in suffix):
                        subs[".".join(parts[:i])] = True
            elif ext in VIDEO and not path.is_symlink():
                videos.append(path)
        stems = Counter(p.stem.casefold() for p in videos)
        for path in videos:
            if only and path != only:
                continue
            key = path.stem.casefold()
            yield path, "Covered" if key in subs else "Review" if stems[key] > 1 else ""


def scan(root, db, deep, emit, only=None):
    db.execute(
        "CREATE TABLE IF NOT EXISTS cache (path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, meta TEXT, votes TEXT)"
    )
    items = list(catalog(root, only))
    for i, (path, override) in enumerate(items, 1):
        language = audio_tag = None
        try:
            st = path.lstat()
            if (
                not stat.S_ISREG(st.st_mode)
                or path.resolve() != path
                or st.st_dev != root.stat().st_dev
            ):
                raise ValueError("Unexpected path")
            if override:
                status = override
                reason = (
                    "English or unlabelled sidecar"
                    if status == "Covered"
                    else "Shared subtitle filename"
                )
            else:
                key = (str(path), st.st_size, st.st_mtime_ns)
                row = db.execute(
                    "SELECT meta,votes FROM cache WHERE path=? AND size=? AND mtime=?", key
                ).fetchone()
                meta, votes = row if row else (json.dumps(probe(path)), None)
                status, reason, duration = json.loads(meta)
                if status == "Audio":
                    audio_tag = reason or None
                    if deep and votes is None:
                        votes = json.dumps(assess(path, reason, duration))
                    if votes:
                        status, reason = json.loads(votes)
                        if status in ("English", "Candidates"):
                            language = reason.split()[0]
                    else:
                        status, reason = "Unchecked", "Audio tag · " + (reason or "unknown")
                if not row or row[1] != votes:
                    db.execute(
                        "INSERT INTO cache VALUES (?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET size=excluded.size,mtime=excluded.mtime,meta=excluded.meta,votes=excluded.votes",
                        (*key, meta, votes),
                    )
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
            if not root.is_dir():
                raise ValueError("Folder disconnected")
            status, reason = "Review", "Could not analyze · " + type(e).__name__
        if i % 20 == 0:
            db.commit()
        emit(
            dict(
                path=str(path),
                status=status,
                reason=reason,
                language=language,
                audio_tag=audio_tag,
                index=i,
                total=len(items),
            )
        )
    db.commit()

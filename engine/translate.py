import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from setup_models import MODELS


def run(cmd):
    with subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace"
    ) as proc:
        try:
            errors = proc.communicate()[1]
        except BaseException:
            proc.kill()
            raise
        if proc.returncode:
            raise RuntimeError(cmd[0] + " failed — " + " ".join(errors.splitlines()[-4:]))
        return errors


def stamp(ms):
    seconds, millis = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def millis(ts):
    h, m, s, ms = map(int, re.split("[:,]", ts))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def split_audio(wav):
    # Seek a quiet 300 ms gap near each five-minute boundary.
    with wave.open(str(wav)) as audio:
        rate = audio.getframerate()
        total = audio.getnframes()
        start = 0
        while start < total:
            end = total
            if total - start > 315 * rate:
                target = start + 300 * rate
                audio.setpos(target - 10 * rate)
                samples = memoryview(audio.readframes(20 * rate)).cast("h")
                width = rate * 3 // 10

                def score(i):
                    return (
                        sum(abs(x) for x in samples[i : i + width : 16]) + abs(i - 10 * rate) // 100
                    )

                gap = min(range(0, len(samples) - width, rate // 10), key=score)
                end = target - 10 * rate + gap + width // 2
            yield start, end
            start = end


def translate(path, args, *, destination=None, progress=lambda msg: None):
    out = destination if destination is not None else path.with_suffix(".en.srt")
    if out.exists():
        return "Skipped existing " + out.name

    def identity():
        st = path.stat()
        return (
            str(path),
            st.st_size,
            st.st_mtime_ns,
            args.language,
            args.track,
            args.no_vad,
            "1.9.6",
            destination is not None,
        )

    source = identity()
    cache = MODELS.parent / "resume"
    cache.mkdir(mode=0o700, exist_ok=True)
    state = cache / (hashlib.sha256(repr(source).encode()).hexdigest() + ".json")
    saved = json.loads(state.read_text()) if state.exists() else []
    with tempfile.TemporaryDirectory(prefix="subtitler-") as tmp:
        wav = Path(tmp) / "audio.wav"
        progress("Extracting audio…")
        run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-xerror",
                "-protocol_whitelist",
                "file",
                "-i",
                str(path),
                "-map",
                f"0:a:{args.track}",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-af",
                "aresample=async=1:first_pts=0",
                "-c:a",
                "pcm_s16le",
                str(wav),
            ]
        )
        parts = list(split_audio(wav))
        if saved:
            progress(f"Resuming after {len(saved)} completed sections")
        started = time.monotonic()
        resumed = len(saved)
        with wave.open(str(wav)) as audio:
            for i, (start, end) in enumerate(parts):
                if i < resumed:
                    continue
                progress(
                    f"Section {i + 1}/{len(parts)} · {stamp(start // 16)[:-4]} – {stamp(end // 16)[:-4]}"
                )
                clip = str(Path(tmp) / "clip.wav")
                audio.setpos(start)
                with wave.open(clip, "wb") as writer:
                    writer.setparams(audio.getparams())
                    writer.writeframes(audio.readframes(end - start))
                base = str(Path(tmp) / str(i))
                cmd = [
                    "whisper-cli",
                    "-m",
                    str(MODELS / "ggml-large-v3-q5_0.bin"),
                    "-l",
                    args.language,
                    "-tr",
                    "-ml",
                    "76",
                    "-sow",
                    "-osrt",
                    "-of",
                    base,
                    "-f",
                    clip,
                    "-t",
                    "6",
                ]
                if not args.no_vad:
                    cmd += [
                        "--vad",
                        "-vm",
                        str(MODELS / "ggml-silero-v6.2.0.bin"),
                        "-vsd",
                        "500",
                        "-vp",
                        "150",
                    ]
                log = run(cmd)
                match = re.search(r"auto-detected language: (\w+)", log)
                result = Path(base + ".srt")
                if not result.exists() and "no speech" not in log.lower():
                    raise RuntimeError("No output — " + " ".join(log.splitlines()[-4:]))
                cues = []
                if result.exists():
                    for block in re.split(r"\n\s*\n", result.read_text().strip()):
                        if not block.strip():
                            continue
                        _, interval, text = block.split("\n", 2)
                        a, b = [start // 16 + millis(v) for v in interval.split(" --> ")]
                        b = min(b, end // 16)
                        if text.strip() and b > a:
                            cues.append([a, b, text.strip()])
                saved.append(cues)
                if len(parts) > 1:
                    with tempfile.NamedTemporaryFile(mode="w", dir=cache, delete=False) as f:
                        json.dump(saved, f)
                    os.replace(f.name, state)
                eta = (time.monotonic() - started) * (len(parts) - i - 1) / (i + 1 - resumed)
                info = f" · {match[1]}" if match and cues else ""
                progress(
                    f"{len(cues)} captions{info} · {round(eta / 60, 1)} min estimated remaining"
                )
        if identity() != source:
            state.unlink(missing_ok=True)
            raise RuntimeError("Video changed during processing. Scan again when copying finishes.")
        data = []
        for section in saved:
            for a, b, text in section:
                data.append(f"{len(data) + 1}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n")
        if data:
            with out.open("xb") as dest:
                try:
                    dest.write("".join(data).encode())
                    dest.flush()
                except BaseException:
                    out.unlink()
                    raise
        state.unlink(missing_ok=True)
        return "Saved " + str(out) if data else "No speech detected — no file written"

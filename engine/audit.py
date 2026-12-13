"""Compare local text captions with a fresh audio pass. No media-side output."""

import argparse
import contextlib
import html
import io
import json
import re
import subprocess
import tempfile
from bisect import bisect_left
from collections import Counter
from html import escape
from pathlib import Path

import scanner as sc
import translate as tr


def tracks(path, audio_index=None):
    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-show_streams",
                "-of",
                "json",
                path,
            ],
            timeout=45,
            stderr=subprocess.DEVNULL,
        )
    )["streams"]
    audio = [x for x in info if x["codec_type"] == "audio"]
    if (
        not audio
        or (len(audio) > 1 and audio_index is None)
        or (audio_index is not None and not 0 <= audio_index < len(audio))
    ):
        names = ", ".join(f"{i + 1} · {sc.tag(a) or 'unknown'}" for i, a in enumerate(audio))
        raise ValueError(
            "Choose an available audio track in Subtitler and retry. "
            + (names or "No audio tracks.")
        )
    for file in sorted(path.parent.iterdir()):
        if file.suffix.lower() not in sc.SUB or file.is_symlink() or not file.is_file():
            continue
        stem = file.stem.casefold()
        key = path.stem.casefold()
        if stem != key and not stem.startswith(key + "."):
            continue
        labels = re.split(r"[. (_-]", stem[len(key) :])
        if stem == key or set(labels) & sc.EN:
            yield file.name, file, "0:s:0"
    for x in info:
        if x["codec_type"] == "subtitle" and sc.tag(x) in sc.EN:
            yield (
                "Embedded track " + str(x["index"]) + " · " + x["codec_name"],
                path,
                "0:" + str(x["index"]),
            )


def read_srt(text):
    cues = []
    for b in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        if not b:
            continue
        _, time, caption = b.split("\n", 2)
        a, z = map(tr.millis, time.split(" --> "))
        plain = html.unescape(re.sub(r"<[^>]*>|\{\\[^}]*\}", "", caption)).strip()
        if z <= a or a < 0:
            raise ValueError("Invalid subtitle timing")
        if plain:
            cues.append((a, z, plain))
    if not cues:
        raise ValueError("No readable captions")
    return sorted(cues)


def convert(path, stream, issues=None):
    if issues is None:
        issues = []
    if path.suffix.lower() == ".srt":
        data = path.read_bytes()
        try:
            text = data.decode(
                "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            )
        except UnicodeError:
            text = data.decode("cp1252", errors="replace")
            issues.append("Used Windows-1252 fallback. Check special characters.")
        cues = []
        timestamp = r"(\d+:\d{2}:\d{2}[,.]\d{3})"
        for i, block in enumerate(
            re.split(r"\n[ \t]*\n+", text.replace("\r\n", "\n").replace("\r", "\n").strip()), 1
        ):
            m = re.search(
                r"(?m)^[ \t]*" + timestamp + r"[ \t]*-->[ \t]*" + timestamp + r"[^\n]*\n", block
            )
            if not m or block.count("-->") != 1:
                issues.append(f"Block {i} · malformed or missing timing")
                continue
            a, b = (tr.millis(v.replace(".", ",")) for v in m.groups())
            caption = html.unescape(re.sub(r"<[^>]*>|\{\\[^}]*\}", "", block[m.end() :])).strip()
            if b <= a or not caption:
                issues.append(f"Block {i} · invalid timing or empty caption at {m[1]}")
                continue
            if cues and cues[-1][0] > a:
                issues.append(f"Block {i} · out of order at {m[1]}")
            cues.append((a, b, caption))
        if not cues:
            raise ValueError("No valid captions")
        return sorted(cues)
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-i",
            path,
            "-map",
            stream,
            "-c:s",
            "srt",
            "-f",
            "srt",
            "pipe:1",
        ],
        stderr=subprocess.DEVNULL,
        timeout=150,
    )
    return read_srt(raw.decode("utf-8-sig"))


def words(t):
    return re.findall(r"[\w']+", t.lower().replace("’", "'"))


def compare(old, new):
    # Score both directions so omissions and extra captions are visible.
    def direction(left, right, reverse):
        starts = [a for a, b, t in right]
        for a, b, text in left:
            loc = bisect_left(starts, a - 90000)
            near = right[loc : bisect_left(starts, b + 90000)]
            match = [
                (c, d, t)
                for c, d, t in near
                if c < b and d > a and min(b, d) - max(a, c) >= min(b - a, d - c) * 0.2
            ]
            other = " ".join(t for c, d, t in match)
            tokens = Counter(words(text))
            both = tokens & Counter(words(other))

            def sensitive(v):
                return {
                    x
                    for x in v
                    if x.isdigit() or x in ("never", "no", "not", "without") or x.endswith("n't")
                }

            flag = ""
            if not match:
                flag = "Existing only" if reverse else "Whisper only"
            elif not tokens or sum(both.values()) / sum(tokens.values()) < 0.65:
                flag = "Wording"
            elif sensitive(tokens) - sensitive(both):
                flag = "Number or negation"
            aligned = [
                (c, d, t) for c, d, t in near if len(tokens) >= 3 and words(t) == words(text)
            ]
            if aligned:
                c, d, t = min(aligned, key=lambda x: abs(x[0] - a))
                if abs(c - a) > 1500 or abs(d - b) > 2000:
                    flag = f"Possible offset · start {(a - c if reverse else c - a) / 1000:+.1f}s"
                    other = t
            if not reverse or flag:
                yield (a, flag or "Similar", text if reverse else other, other if reverse else text)

    return sorted(set(direction(new, old, False)) | set(direction(old, new, True)))


def section(name, rows):
    flags = sum(flag != "Similar" for _, flag, _, _ in rows)
    cells = []
    for t, flag, old, new in rows:
        kind = "same" if flag == "Similar" else "flag"
        cells.append(
            f'<tr class="{kind}"><td>{tr.stamp(t)}</td><td>{escape(flag)}</td><td>{escape(old)}</td><td>{escape(new)}</td></tr>'
        )
    return (
        f"<h3>{escape(name)} · {flags} review rows</h3><table><thead><tr><th>Time</th><th>Check</th><th>Existing</th><th>Whisper English</th></tr></thead><tbody>"
        + "".join(cells)
        + "</tbody></table>"
    )


HEADER = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Subtitle comparison</title><style>body{font:16px/1.5 system-ui;max-width:1200px;margin:2em auto;padding:0 16px;color:#20303b}
table{width:100%;border-collapse:collapse}td,th{padding:10px;text-align:left;border-bottom:1px solid #ccd5df;vertical-align:top;white-space:pre-wrap;overflow-wrap:anywhere}
th{position:sticky;top:0;background:#183847;color:white}th:nth-child(n+3){width:35%}.flag{background:#fff3d9}input:checked~section .same{display:none}
h2{margin-top:2em}h2,h3{overflow-wrap:anywhere}</style><h1>Subtitle comparison</h1>
<p>These are prompts for review, not a correctness score. Each pass checks words in overlapping cues in both directions. One passage can appear twice. A positive start offset means the existing cue starts later. Different translations, sound descriptions and splits can all be valid. Whisper can also be wrong.</p>
<input type=checkbox checked id=filter><label for=filter> Show flagged rows only</label>"""


def audit_one(root, path, folder, num, track, findings):
    if not (
        path.is_relative_to(root)
        and path.resolve() == path
        and path.is_file()
        and path.stat().st_dev == root.stat().st_dev
        and path.suffix.lower() in sc.VIDEO
    ):
        raise ValueError("File moved or unavailable")
    existing = []
    notes = []
    for name, file, stream in tracks(path, track):
        issues = []
        try:
            existing.append((name, convert(file, stream, issues), issues))
            if issues:
                notes.append(
                    "<h3>"
                    + escape(name)
                    + " · source warnings</h3><p>"
                    + "<br>".join(map(escape, issues))
                    + "</p>"
                )
        except (ValueError, OSError, subprocess.SubprocessError):
            notes.append(
                f"<p>{escape(name)} · Could not extract text. Check for image subtitles, encoding or format problems.</p>"
            )
    if existing:
        output = folder / f"{num:04}.whisper.en.srt"
        args = argparse.Namespace(language="auto", track=track or 0, no_vad=False)
        with contextlib.redirect_stdout(io.StringIO()):
            tr.translate(path, args, destination=output)
        if not output.exists():
            raise ValueError("Whisper found no dialogue")
        fresh = read_srt(output.read_text())
        for name, cues, issues in existing:
            rows = compare(cues, fresh)
            notes.append(section(name, rows))
            findings.append(
                {
                    "track": name,
                    "source_warnings": issues,
                    "review": [
                        {"time_ms": a, "finding": flag, "existing": old, "reference": new}
                        for a, flag, old, new in rows
                        if flag != "Similar"
                    ],
                }
            )
    return "".join(notes) or "<p>No English or unlabelled track found. Check manually.</p>"


def audit(library, paths, track=None, emit=None):
    if emit is None:

        def emit(**data):
            return print(json.dumps(data), flush=True)

    success = True
    root = sc.HOME / "Comparisons"
    if root.resolve() != root:
        raise ValueError("Unexpected report location")
    root.mkdir(exist_ok=True, mode=0o700)
    folder = Path(tempfile.mkdtemp(prefix="Check-", dir=root))
    report = folder / "Comparison.html"
    movies = []
    with report.open("x", encoding="utf-8") as page:
        page.write(HEADER + f"<p>Audio track {(track or 0) + 1}</p>")
        for n, path in enumerate(paths, 1):
            emit(progress=f"Comparing movie {n} of {len(paths)} · Full audio pass")
            item = {"path": str(path), "tracks": []}
            movies.append(item)
            try:
                body = audit_one(library, path, folder, n, track, item["tracks"])
            except Exception as exc:
                item["error"] = str(exc)
                body = "<p>Manual review required · " + escape(str(exc)) + "</p>"
            if "<table>" not in body or "Could not extract text" in body:
                success = False
            page.write(f"<section><h2>{n:04} · {escape(str(path))}</h2>{body}</section>")
            page.flush()
    data = folder / "comparison.json"
    data.write_text(json.dumps(movies, ensure_ascii=False, indent=2))
    emit(
        report=str(report),
        data=str(data),
        success=success,
        review_rows=sum(len(t["review"]) for m in movies for t in m["tracks"]),
    )
    return success

"""Subtitler command-line interface. JSON mode writes one event per line."""

import argparse
import json
import os
import shutil
import signal
import sqlite3
import sys
from pathlib import Path

import audit
import scanner
import setup_models
import worker
from setup_models import HOME


def parser():
    p = argparse.ArgumentParser(
        prog="subtitler", description="Local video language detection and English subtitles."
    )
    p.add_argument("--version", action="version", version="%(prog)s 0.1.0")
    subs = p.add_subparsers(dest="command", required=True)
    for name, help_text in [
        ("doctor", "Check dependencies and model files"),
        ("models", "Download and verify models"),
        ("scan", "Inspect tracks without modifying media"),
        ("detect", "Sample speech and identify languages"),
        ("subtitle", "Plan or write English SRT files"),
        ("compare", "Compare existing text tracks against fresh English captions"),
    ]:
        sp = subs.add_parser(name, help=help_text, description=help_text)
        sp.add_argument("--json", action="store_true", help="Stream JSON Lines to stdout")
        if name in ("doctor", "models"):
            continue
        sp.add_argument("paths", nargs="+", type=Path, help="Video files or folders (recursive)")
        if name in ("subtitle", "compare"):
            sp.add_argument("--track", type=int, help="Audio track number, starting at 1")
        if name == "subtitle":
            sp.add_argument(
                "--language", default="auto", help="Spoken language code, e.g. ja, it, or auto"
            )
            sp.add_argument(
                "--all",
                action="store_true",
                help="Also subtitle English or uncertain single-track files",
            )
            group = sp.add_mutually_exclusive_group()
            group.add_argument(
                "--write", action="store_true", help="Write new .en.srt files beside videos"
            )
            group.add_argument(
                "--dry-run", action="store_true", help="Only list planned writes (default)"
            )
    return p


def run(args):
    def event(kind, **fields):
        if args.json:
            print(json.dumps(dict(event=kind, **fields)), flush=True)
        else:
            print(kind, *fields.values(), sep="  ", flush=True)

    worker.progress = lambda text: event("progress", message=text)
    if args.command == "models":
        setup_models.install(worker.progress)
        event("done", status="verified")
        return 0
    tools = {k: shutil.which(k) for k in ("ffprobe", "ffmpeg", "whisper-cli")}
    models = {k: (setup_models.MODELS / k).is_file() for k in setup_models.WEIGHTS}
    if args.command == "doctor":
        ready = all(tools.values()) and all(models.values())
        event("doctor", ready=ready, tools=tools, models=models)
        return 0 if ready else 1
    if args.command != "scan" and not all(models.values()):
        raise ValueError("Run subtitler models first")
    if not tools["ffprobe"] or (args.command != "scan" and not all(tools.values())):
        raise ValueError("Run subtitler doctor to check tools")
    if getattr(args, "track", None) is not None and args.track < 1:
        raise ValueError("Track numbers start at 1")
    track = args.track - 1 if getattr(args, "track", None) else None
    HOME.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(HOME / "library.sqlite")
    seen = set()
    failed = planned = created = 0
    for original in args.paths:
        root = original.expanduser().resolve(strict=True)
        single = None
        if root.is_file():
            if root.suffix.lower() not in scanner.VIDEO:
                raise ValueError(f"Unsupported video: {root}")
            single = root
            root = root.parent
        if not root.is_dir():
            raise ValueError("Expected video or directory")
        rows = []

        def collect(row):
            if row["path"] in seen:
                return
            seen.add(row["path"])
            rows.append(row)
            event("item", **row)

        deep = args.command == "detect" or (args.command == "subtitle" and not args.all)
        scanner.scan(root, db, deep, collect, only=single)
        for row in rows:
            path = Path(row["path"])
            if row["reason"].startswith("Could not analyze"):
                failed += 1
                continue
            if args.command == "compare" and row["status"] == "Covered":

                def announce(**data):
                    event("report" if "report" in data else "progress", **data)

                if not audit.audit(root, [path], track, emit=announce):
                    failed += 1
            if args.command != "subtitle" or row["status"] == "Covered":
                continue
            if row["status"] != "Candidates" and not args.all:
                continue
            try:
                destination = worker.generate(db, root, path, track, args.language, plan=True)
                event("plan", path=str(path), output=str(destination))
                planned += 1
                if args.write:
                    result = worker.generate(db, root, path, track, args.language)
                    if result.startswith("Saved "):
                        created += 1
                        event("saved", path=str(path), output=str(destination))
                    else:
                        failed += 1
                        event("skipped", path=str(path), message=result)
            except Exception as exc:
                failed += 1
                event("error", path=str(path), message=str(exc))
    event("done", videos=len(seen), planned=planned, created=created, failed=failed)
    return 1 if failed else 0


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    argv = sys.argv[1:]
    if argv[:1] == ["--json"]:
        argv = argv[1:] + ["--json"]
    args = parser().parse_args(argv)
    try:
        sys.exit(run(args))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        if args.json:
            print(json.dumps(dict(event="error", message=str(exc))))
        else:
            print(str(exc), file=sys.stderr)
        sys.exit(1)

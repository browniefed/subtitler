# Subtitler automation

Invoke the launcher in this directory. Arguments are non-interactive. Pass paths as separate arguments, including paths containing spaces. Use absolute paths for predictable automation.

1. Run `./subtitler doctor --json` to check executables and model presence. Run `./subtitler models --json` when model setup or checksum verification is requested. This can download weights.
2. Run `./subtitler scan --json PATH` for metadata or `./subtitler detect --json PATH` for sampled language detection.
3. Use `./subtitler subtitle --dry-run --json PATH` to preview the intended writes. Feed explicit file paths for a subset.
4. Use `./subtitler subtitle --write --json PATH` when the user requests subtitle creation. The default scope is Candidates. Use `--all` only for an intentionally broader scope. Choose `--track N` for multi-audio sources. Track numbers start at 1.
5. Use `./subtitler compare --json PATH` to audit covered videos. Each report event provides local HTML and JSON paths. Check the review rows before claiming anything about accuracy.

## Process contract

With `--json`, stdout is newline-delimited JSON. Parse one object per line. Human-readable progress messages may change. Read the event type and structured fields instead. Invalid argument syntax prints usage on stderr.

| Event | Fields |
| --- | --- |
| doctor | ready, tools, models |
| item | path, status, language, audio_tag, reason, index, total |
| plan, saved | path, output |
| progress | message or progress |
| report | report, data, success, review_rows |
| error, skipped | message, optional path |
| done | videos, planned, created, failed for media commands |

Statuses are Candidates, English, Review, Covered and Unchecked. Language is a detected code or null. Audio tags are metadata and may be missing or wrong. A cached result may appear during a metadata-only scan. Index and total are per input. A nonzero review row count is not a process failure.

Exit 0 means successful processing, 1 means an operational or partial failure, 2 means invalid argument syntax, and 130 means interrupted. Inspect per-file events after failures. Do not run concurrent jobs on the same video. Keep local logs, reports, media, paths and model files out of commits.

## Development checks

Run `PYTHONPATH=engine python3 -m unittest discover -s tests` and `./scripts/build.sh` on macOS. The release build packages an explicit list of source files. Keep the app and CLI on the same processing engine.

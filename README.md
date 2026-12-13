# Subtitler

Scan folders for videos, identify spoken languages and generate English subtitles on Apple Silicon. The macOS app and non-interactive CLI share one local engine, cache and model directory.

**Scanning is read-only.** Subtitler writes new English SRT files only after an explicit action. It skips videos with recognized English subtitles or unlabelled sidecars. It never needs a media server.

## Install

Use an Apple Silicon Mac running macOS 14 or newer. Install the command-line dependencies with [Homebrew](https://brew.sh/).

```sh
brew install python@3.12 ffmpeg whisper.cpp
```

Get the [latest release](https://github.com/browniefed/subtitler/releases/latest). The app archive includes the SwiftUI interface and engine scripts. The CLI archive works independently. Neither archive includes Homebrew tools or model weights.

- **App** — Unzip the app, move it to Applications and open Setup. The build is ad-hoc signed and has no Apple notarization. macOS may block first launch.
- **CLI** — Extract the CLI archive and run `./subtitler` from its folder. Keep the launcher and `engine` together. You can also run the launcher directly from a Git checkout.

Download and verify the local models in Setup or from the CLI.

```sh
./subtitler models
./subtitler doctor --json
```

The first model setup downloads about 1.23 GB from Hugging Face and checks SHA-256 hashes. After setup, scanning, transcription, translation and comparison run offline. No audio or video is sent to a service.

## Using the app

1. Choose **Folder**. **Scan tracks** reads metadata, while **Detect languages** also samples speech. Both are recursive.
2. Select **Candidates** to see probable non-English videos. Check **Review** for conflicting samples, multiple audio tracks and unclear speech.
3. Select videos and click **Create subtitles**. Check the audio track and spoken language before confirming. Selecting English videos creates English captions.
4. For existing subtitles, select **Covered**, choose videos and use **Compare**. Use the one-based audio track picker for multi-audio files. **Reports** reopens the comparison folder.

A movie named `Example.mkv` gets a sibling named `Example.en.srt`. Existing output files are never overwritten. Keep the source mounted and avoid running two jobs on the same file.

## CLI

```sh
# Inspect media without translation
./subtitler scan --json "/path/to/videos"
./subtitler detect --json "/path/to/videos"

# Plan, then write only likely non-English titles
./subtitler subtitle --dry-run --json "/path/to/videos"
./subtitler subtitle --write --json "/path/to/videos"

# Explicitly include English or uncertain videos, choose audio track 2
./subtitler subtitle --all --track 2 --language ja --write "/path/to/video.mkv"

# Inspect existing captions against a fresh pass
./subtitler compare --track 1 --json "/path/to/video.mkv"
```

The default subtitle command is a dry run. Use `--all` for short clips that cannot supply two samples. It broadens eligibility to uncovered files, including English, and still requires a track number for multi-audio videos. `--language` specifies the spoken language for generation. The output language is English. See [AGENTS.md](AGENTS.md) for exit codes and JSON events.

## What to expect

- Whisper Base checks up to four 25-second excerpts. Two high-confidence matching samples with detected speech are required. Mixed dialogue, dubbing, music or incorrect tags can mislead detection.
- Whisper Large-v3 Q5 and Silero VAD process audio in roughly five-minute sections. Restart an interrupted job with the same file and settings to reuse completed sections. FFmpeg extracts mono audio again.
- Comparison reads English text tracks and unlabelled sidecars. It writes a fresh SRT, HTML report and machine-readable JSON to a new local comparison folder. It flags missing passages, word differences, numeric or negative expressions, and possible timing offsets. This is heuristic review. Stylistic differences may be valid, and repeated model errors can go unnoticed. Bitmap subtitles require separate OCR.
- The app stores paths, scan results, model files, interrupted job checkpoints and reports under `~/Library/Application Support/Subtitler`. Reports contain dialogue. Avoid sharing them unintentionally.

## Development

Use Xcode command-line tools with a macOS 14 or newer SDK. The Python code uses the standard library. The app uses [whisper.cpp](https://github.com/ggml-org/whisper.cpp), [Whisper](https://github.com/openai/whisper), [Silero VAD](https://github.com/snakers4/silero-vad) and [FFmpeg](https://ffmpeg.org/).

```sh
PYTHONPATH=engine python3 -m unittest discover -s tests
./scripts/build.sh
```

The build creates the application and CLI archives with SHA-256 checksum files under `dist/`. Tests use temporary fixtures and do not require model downloads.

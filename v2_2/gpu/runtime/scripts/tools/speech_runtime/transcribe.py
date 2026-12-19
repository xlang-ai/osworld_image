"""Transcribe an operator-supplied audio/video file using the pinned local model."""

import argparse
import json
from pathlib import Path

MODEL_ID = "Systran/faster-whisper-small.en"
MODEL_REVISION = "d1d751a5f8271d482d14ca55d9e2deeebbae577f"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args()
    if not args.input.is_file() or not args.model_dir.is_dir():
        parser.error("Input and local model directory must exist")
    from faster_whisper import WhisperModel

    model = WhisperModel(str(args.model_dir), device="cpu", compute_type="int8")
    segments, info = model.transcribe(
        str(args.input), language="en", beam_size=5, word_timestamps=True
    )
    result = {
        "model": MODEL_ID,
        "revision": MODEL_REVISION,
        "language": info.language,
        "duration_seconds": info.duration,
        "warning": "Automatic recognition is fallible; inspect disputed words and timings.",
        "segments": [
            {
                "start": s.start,
                "end": s.end,
                "text": s.text,
                "words": [
                    {
                        "start": w.start,
                        "end": w.end,
                        "word": w.word,
                        "probability": w.probability,
                    }
                    for w in s.words or []
                ],
            }
            for s in segments
        ],
    }
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()

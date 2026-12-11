#!/usr/bin/env python3
"""Generate the isolated Japanese male Pocket TTS audition and line WAVs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import soundfile as sf


REVISION = "6bfc869a67f0a58fef45349d7f24c741c7ebb58c"
SAMPLE_RATE = 24_000


def speech_text(value: str | dict[str, str]) -> str:
    text = value.get("speech", "") if isinstance(value, dict) else value
    return text.replace("御社", "おんしゃ").replace("PR", "ピーアール")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8-sig"))
    item = next(c for c in config["campaigns"] if c["id"] == "jp-male")

    from pocket_tts import TTSModel

    model_uri = f"hf://takuma104/pocket-tts-ja-cc/japanese.yaml@{REVISION}"
    voice_uri = f"hf://takuma104/pocket-tts-ja-cc/voices/male_01.wav@{REVISION}"
    model = TTSModel.load_model(config=model_uri)
    voice = model.get_state_for_audio_prompt(voice_uri)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "lines").mkdir(exist_ok=True)

    audition_text = "皆さんは、りゅうきゅう大学の学生をどれくらい知っていますか？"
    audition = model.generate_audio(voice, audition_text).detach().cpu().numpy()
    sf.write(args.out / "audition.wav", audition, SAMPLE_RATE, subtype="PCM_16")

    manifest: dict[str, Any] = {
        "model": "takuma104/pocket-tts-ja-cc",
        "revision": REVISION,
        "license": "CC BY 4.0",
        "voice_prompt": "male_01.wav, synthetic fictional voice generated with Irodori-TTS-v4.1-Small",
        "audition_text": audition_text,
        "lines": [],
    }
    for index, raw in enumerate(item["script"]):
        text = speech_text(raw)
        audio = model.generate_audio(voice, text).detach().cpu().numpy()
        path = args.out / "lines" / f"{index:02}.wav"
        sf.write(path, audio, SAMPLE_RATE, subtype="PCM_16")
        manifest["lines"].append({"index": index, "text": text, "file": f"lines/{index:02}.wav", "duration_seconds": round(len(audio) / SAMPLE_RATE, 3)})

    (args.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Generated {len(manifest['lines'])} line WAVs with Pocket TTS {REVISION}")


if __name__ == "__main__":
    main()


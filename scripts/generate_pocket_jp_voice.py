#!/usr/bin/env python3
"""Generate the isolated Japanese male Pocket TTS audition and line WAVs."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import soundfile as sf


REVISION = "6bfc869a67f0a58fef45349d7f24c741c7ebb58c"
SAMPLE_RATE = 24_000


def save_pcm16_checked(samples, path: Path) -> dict[str, Any]:
    import numpy as np

    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    if not len(samples) or not np.isfinite(samples).all():
        raise RuntimeError(f"Pocket TTS generated empty or non-finite samples: {path}")
    pre_peak = float(np.max(np.abs(samples)))
    if pre_peak <= 1e-8:
        raise RuntimeError(f"Pocket TTS generated silence: {path}")
    pre_clip_count = int(np.count_nonzero(np.abs(samples) >= 1.0))
    safe = samples * min(0.95 / pre_peak, 1.0)
    sf.write(path, safe, SAMPLE_RATE, subtype="PCM_16")
    pcm, pcm_rate = sf.read(path, dtype="float32")
    if pcm_rate != SAMPLE_RATE:
        raise RuntimeError(f"Unexpected PCM rate after write: {path}")
    pcm_i16, _ = sf.read(path, dtype="int16")
    post_clip_count = int(np.count_nonzero(np.abs(pcm_i16.astype(np.int32)) >= 32767))
    if post_clip_count:
        raise RuntimeError(f"Clipping detected after PCM16 conversion: {path}")
    quantization_error = safe - np.asarray(pcm, dtype=np.float32).reshape(-1)
    error_rms = float(np.sqrt(np.mean(quantization_error * quantization_error)))
    return {
        "duration_seconds": round(len(samples) / SAMPLE_RATE, 3),
        "sample_rate_hz": SAMPLE_RATE,
        "pre_pcm_peak_dbfs": round(20 * math.log10(max(pre_peak, 1e-9)), 2),
        "pre_pcm_clipped_sample_count": pre_clip_count,
        "pcm16_peak_dbfs": round(20 * math.log10(max(float(np.max(np.abs(pcm))), 1e-9)), 2),
        "pcm16_clipped_sample_count": post_clip_count,
        "pcm16_quantization_noise_rms": round(error_rms, 8),
        "pcm16_quantization_snr_db": round(20 * math.log10(max(float(np.sqrt(np.mean(safe * safe))), 1e-9) / max(error_rms, 1e-12)), 2),
        "peak_safety_gain_db": round(20 * math.log10(min(0.95 / pre_peak, 1.0)), 2),
    }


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
    audio_checks: dict[str, Any] = {"audition.wav": save_pcm16_checked(audition, args.out / "audition.wav")}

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
        metrics = save_pcm16_checked(audio, path)
        audio_checks[f"lines/{index:02}.wav"] = metrics
        manifest["lines"].append({"index": index, "text": text, "file": f"lines/{index:02}.wav", **metrics})

    manifest["pcm_conversion_checks"] = audio_checks
    (args.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Generated {len(manifest['lines'])} line WAVs with Pocket TTS {REVISION}")


if __name__ == "__main__":
    main()


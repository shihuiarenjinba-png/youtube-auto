#!/usr/bin/env python3
"""Render the four closed-survey campaign videos on a Linux Actions runner."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import shutil
import subprocess
import urllib.request
import html
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import qrcode
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "campaign" / "survey_ads.json"
ASSETS = ROOT / "assets" / "survey-campaign" / "presenters"
SCENE_SECONDS = [7, 10, 8, 9, 12, 9]
END_SECONDS = 5
QR_LEAD_SECONDS = 0.8
FPS = 30
SAMPLE_RATE = 24000
SILENCE_SECONDS = 0.30
CAPTION_SIZE = 62


def _line_text(value: str | dict[str, str]) -> tuple[str, str]:
    if isinstance(value, dict):
        return value.get("speech", ""), value.get("caption", value.get("speech", ""))
    return value, value


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    choices = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in choices:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def srt_time(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    whole, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{whole:02},{ms:03}"


def add_qr(url: str, path: Path) -> None:
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=12, border=4)
    qr.add_data(url)
    qr.make(fit=True)
    qr.make_image(fill_color="#10243A", back_color="white").convert("RGB").save(path)
    image = cv2.imread(str(path))
    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(image)
    if decoded != url:
        raise RuntimeError(f"QR verification failed: {path.name}")


def make_overlays(out_dir: Path, url: str, language: str) -> tuple[Path, Path, Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    qr_file = out_dir / "qr.png"
    add_qr(url, qr_file)
    qr_image = Image.open(qr_file).convert("RGBA")
    disclosure = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(disclosure)
    label = "AI生成の架空の成人出演者｜独立した需要調査" if language == "ja" else "AI-generated fictional adult presenter | Independent research"
    f = font(28, bold=True)
    box = draw.textbbox((0, 0), label, font=f)
    width = box[2] - box[0] + 54
    left = (1080 - width) // 2
    draw.rounded_rectangle((left, 48, left + width, 112), radius=16, fill=(8, 19, 32, 205))
    draw.text((left + 27, 61), label, font=f, fill="white")
    disclosure_file = out_dir / "disclosure-overlay.png"
    disclosure.save(disclosure_file)

    # Keep the QR off the right-side controls used by Reels/Shorts/TikTok.
    # It appears on the centered end card, rather than under platform UI.
    qr_overlay = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    qr_overlay_file = out_dir / "qr-overlay.png"
    qr_overlay.save(qr_overlay_file)

    hook = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    hdraw = ImageDraw.Draw(hook)
    hook_text = "企業と学生の交流に\nニーズはありますか？" if language == "ja" else "Could student connections\nhelp your business?"
    hf = font(64, bold=True)
    hbox = hdraw.multiline_textbbox((0, 0), hook_text, font=hf, spacing=14, align="center", stroke_width=0)
    hwidth = hbox[2] - hbox[0] + 72
    hheight = hbox[3] - hbox[1] + 56
    hleft = (1080 - hwidth) // 2
    htop = 1080
    hdraw.rounded_rectangle((hleft, htop, hleft + hwidth, htop + hheight), radius=28, fill=(8, 19, 32, 220))
    hdraw.multiline_text((540, htop + hheight // 2), hook_text, font=hf, fill="white", anchor="mm", spacing=14, align="center")
    hook_file = out_dir / "opening-hook.png"
    hook.save(hook_file)

    card = Image.new("RGB", (1080, 1920), "#0B1420")
    cdraw = ImageDraw.Draw(card)
    cdraw.rounded_rectangle((72, 60, 1008, 1860), radius=42, fill="#F7F8FC")
    title = "アンケートにご協力ください" if language == "ja" else "Share your perspective"
    cdraw.text((540, 200), title, font=font(54, bold=True), fill="#10243A", anchor="mm")
    cdraw.text((540, 285), "QRコードから回答できます" if language == "ja" else "Scan to open the survey", font=font(32), fill="#40536A", anchor="mm")
    card.paste(qr_image.resize((710, 710), Image.Resampling.LANCZOS), (185, 420))
    cdraw.text((540, 1200), "AI生成の架空の成人出演者" if language == "ja" else "AI-generated fictional adult presenter", font=font(27), fill="#40536A", anchor="mm")
    cdraw.text((540, 1260), "独立した事業構想の需要調査" if language == "ja" else "Independent market research for a proposed initiative", font=font(26), fill="#40536A", anchor="mm")
    cdraw.text((540, 1365), "琉球大学の公認事業ではありません" if language == "ja" else "Not endorsed by a university", font=font(25), fill="#40536A", anchor="mm")
    cdraw.text((540, 1450), "プロフィールのリンクや画面のQRコードから" if language == "ja" else "From the link in our profile or the on-screen QR code", font=font(25, bold=True), fill="#10243A", anchor="mm")
    cdraw.text((540, 1740), "question-for-market-production.lingering-salad-74bc.workers.dev", font=font(18), fill="#526274", anchor="mm")
    card_file = out_dir / "end-card.png"
    card.save(card_file)
    return disclosure_file, qr_overlay_file, card_file, hook_file


def normalize_voice(samples: np.ndarray) -> tuple[np.ndarray, dict[str, float]]:
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    if len(samples) == 0 or not np.isfinite(samples).all():
        raise RuntimeError("TTS returned empty or invalid audio")
    peak_before = float(np.max(np.abs(samples)))
    if peak_before <= 1e-7:
        raise RuntimeError("TTS returned silence")
    clipped_before = int(np.count_nonzero(np.abs(samples) >= 1.0))
    samples = samples * min(0.95 / peak_before, 1.5)
    peak_after = float(np.max(np.abs(samples)))
    frame = max(1, int(SAMPLE_RATE * 0.05))
    blocks = samples[: len(samples) // frame * frame].reshape(-1, frame)
    rms = np.sqrt(np.mean(blocks * blocks, axis=1))
    active = float(np.mean(rms > 10 ** (-50 / 20))) if len(rms) else 0.0
    report = {
        "duration_seconds": round(len(samples) / SAMPLE_RATE, 3),
        "peak_dbfs_before_normalization": round(20 * math.log10(max(peak_before, 1e-7)), 2),
        "peak_dbfs_after_normalization": round(20 * math.log10(max(peak_after, 1e-7)), 2),
        "clipped_samples_before_normalization": clipped_before,
        "clipped_samples_after_normalization": int(np.count_nonzero(np.abs(samples) >= 1.0)),
        "rms_dbfs": round(20 * math.log10(max(float(np.sqrt(np.mean(samples * samples))), 1e-7)), 2),
        "active_50ms_frame_ratio": round(active, 4),
    }
    return samples, report


def _prosody(value: str | dict[str, Any], default_speed: float) -> dict[str, Any]:
    raw = value.get("prosody", {}) if isinstance(value, dict) else {}
    return {
        "role": raw.get("role", "neutral"),
        "speed": float(raw.get("speed", default_speed)),
        "pause_after_seconds": float(raw.get("pause_after_seconds", 0.30)),
        "gain_db": float(raw.get("gain_db", 0.0)),
        "pitch_shift_semitones": float(raw.get("pitch_shift_semitones", 0.0)),
        "emphasis_words": list(raw.get("emphasis_words", [])),
        "emphasis_gain_db": float(raw.get("emphasis_gain_db", 1.0)),
    }


def _token_emphasis_windows(tokens: list[Any], phrases: list[str], duration: float) -> list[tuple[float, float]]:
    token_words: list[tuple[str, float, float]] = []
    for token in tokens:
        text = str(getattr(token, "text", ""))
        start = getattr(token, "start_ts", None)
        end = getattr(token, "end_ts", None)
        if start is None or end is None:
            continue
        for word in re.findall(r"[\w'-]+", text.casefold()):
            token_words.append((word, max(0.0, float(start)), min(duration, float(end))))
    windows = []
    for phrase in phrases:
        words = re.findall(r"[\w'-]+", phrase.casefold())
        if not words:
            continue
        for offset in range(0, len(token_words) - len(words) + 1):
            if [row[0] for row in token_words[offset:offset + len(words)]] == words:
                windows.append((token_words[offset][1], token_words[offset + len(words) - 1][2]))
                break
    return [(start, end) for start, end in windows if end > start]


def _gain_shape(length: int, sample_rate: int, base_db: float, emphasis: list[tuple[float, float]], emphasis_db: float) -> np.ndarray:
    if length == 0:
        return np.empty(0, dtype=np.float32)
    db = np.full(length, base_db, dtype=np.float32)
    ramp = max(1, round(0.08 * sample_rate))
    for start_s, end_s in emphasis:
        left = max(0, min(length, round(start_s * sample_rate)))
        right = max(left, min(length, round(end_s * sample_rate)))
        if right <= left:
            continue
        envelope = np.ones(right - left, dtype=np.float32)
        ramp_n = min(ramp, max(1, (right - left) // 2))
        if ramp_n > 1:
            ramp_in = 0.5 - 0.5 * np.cos(np.linspace(0.0, math.pi, ramp_n, dtype=np.float32))
            envelope[:ramp_n] = ramp_in
            envelope[-ramp_n:] = ramp_in[::-1]
        db[left:right] += envelope * emphasis_db
    return np.power(10.0, db / 20.0).astype(np.float32)


def synthesize_lines(pipeline: Any, lines: list[str | dict[str, Any]], voice: str, *, speed: float = 1.05, pocket_parts_dir: Path | None = None, default_pause: float = 0.30) -> tuple[np.ndarray, list[dict[str, Any]], list[dict[str, Any]]]:
    all_audio: list[np.ndarray] = []
    cues: list[dict[str, Any]] = []
    settings: list[dict[str, Any]] = []
    cursor = 0.25
    all_audio.append(np.zeros(round(cursor * SAMPLE_RATE), dtype=np.float32))
    for index, raw_line in enumerate(lines):
        line, caption = _line_text(raw_line)
        p = _prosody(raw_line, speed)
        if not isinstance(raw_line, dict) or not raw_line.get("prosody"):
            p["pause_after_seconds"] = default_pause
        if pocket_parts_dir is not None:
            audio_file = pocket_parts_dir / "lines" / f"{index:02}.wav"
            samples, sample_rate = sf.read(audio_file, dtype="float32")
            if sample_rate != SAMPLE_RATE:
                raise RuntimeError(f"Pocket TTS sample rate mismatch: {sample_rate} in {audio_file}")
            chunks = [(np.asarray(samples, dtype=np.float32).reshape(-1), [])]
        else:
            chunks = []
            for result in pipeline(line, voice=voice, speed=p["speed"]):
                audio = getattr(result, "audio", None)
                if audio is None:
                    audio = result[2]
                tokens = getattr(result, "tokens", None) or []
                chunks.append((np.asarray(audio, dtype=np.float32).reshape(-1), tokens))
        chunk_audio: list[np.ndarray] = []
        emphasis_offset = 0
        aligned_count = 0
        for samples, tokens in chunks:
            windows = _token_emphasis_windows(tokens, p["emphasis_words"], len(samples) / SAMPLE_RATE)
            aligned_count += len(windows)
            if windows:
                gain = _gain_shape(len(samples), SAMPLE_RATE, p["gain_db"], windows, p["emphasis_gain_db"])
            else:
                has_emphasis = any(word.casefold() in line.casefold() for word in p["emphasis_words"])
                sentence_gain = p["gain_db"] + (p["emphasis_gain_db"] if has_emphasis else 0.0)
                gain = _gain_shape(len(samples), SAMPLE_RATE, sentence_gain, [], 0.0)
            chunk_audio.append(samples * gain)
            emphasis_offset += len(samples)
        sentence = np.concatenate(chunk_audio) if chunk_audio else np.empty(0, dtype=np.float32)
        if len(sentence) == 0:
            raise RuntimeError(f"TTS returned no speech for {line!r}")
        start = cursor
        end = start + len(sentence) / SAMPLE_RATE
        cues.append({"start": start, "end": end, "text": caption})
        settings.append({
            "line": index,
            "role": p["role"],
            "model_speed": p["speed"] if pocket_parts_dir is None else None,
            "model_speed_supported": pocket_parts_dir is None,
            "pause_after_seconds": p["pause_after_seconds"],
            "gain_db": p["gain_db"],
            "pitch_shift_semitones": 0.0,
            "requested_pitch_shift_semitones": p["pitch_shift_semitones"],
            "pitch_shift_applied": False,
            "emphasis_words": p["emphasis_words"],
            "emphasis_gain_db": p["emphasis_gain_db"],
            "emphasis_alignment": "word_timing" if aligned_count else "sentence_role_only",
            "aligned_emphasis_windows": aligned_count,
        })
        all_audio.append(sentence)
        cursor = end
        if p["pause_after_seconds"] > 0 and index != len(lines) - 1:
            pause = np.zeros(round(p["pause_after_seconds"] * SAMPLE_RATE), dtype=np.float32)
            all_audio.append(pause)
            cursor += len(pause) / SAMPLE_RATE
    return np.concatenate(all_audio), cues, settings


def write_srt(cues: list[dict[str, Any]], path: Path) -> None:
    rows = []
    for i, cue in enumerate(cues, start=1):
        rows.extend([str(i), f"{srt_time(cue['start'])} --> {srt_time(cue['end'])}", cue["text"], ""])
    path.write_text("\n".join(rows), encoding="utf-8")


def ass_time(seconds: float) -> str:
    centiseconds = round(seconds * 100)
    hours, centiseconds = divmod(centiseconds, 360000)
    minutes, centiseconds = divmod(centiseconds, 6000)
    whole_seconds, centiseconds = divmod(centiseconds, 100)
    return f"{hours}:{minutes:02}:{whole_seconds:02}.{centiseconds:02}"


def write_ass(cues: list[dict[str, Any]], path: Path, language: str) -> dict[str, int]:
    font_name = "Noto Sans CJK JP" if language == "ja" else "DejaVu Sans"
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920",
        "WrapStyle: 2", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_name},{CAPTION_SIZE},&H00FFFFFF,&H000000FF,&HCC000000,&H80000000,1,0,1,4,1,2,55,230,320,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    max_lines = 0
    for cue in cues:
        max_width = 840
        measure_font = font(CAPTION_SIZE, bold=True)
        wrapped: list[str] = []
        current = ""
        # Break on spaces/punctuation first, then by glyph when a single token is too wide.
        if language == "ja":
            phrases = [part for part in re.split(r"(?<=[、。！？])", cue["text"]) if part]
            units = []
            for phrase in phrases:
                if measure_font.getlength(phrase) <= max_width:
                    units.append(phrase)
                else:
                    units.extend(list(phrase))
        else:
            units = cue["text"].split(" ")
        for unit in units:
            candidate = current + (" " if current and language != "ja" else "") + unit
            if current and measure_font.getlength(candidate) > max_width:
                wrapped.append(current)
                current = unit
            else:
                current = candidate
        if current:
            wrapped.append(current)
        if len(wrapped) > 3:
            raise RuntimeError(f"Caption exceeds three lines ({len(wrapped)}): {cue['text']}")
        max_lines = max(max_lines, len(wrapped))
        escaped = [line.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}") for line in wrapped]
        text = r"\N".join(escaped)
        lines.append(f"Dialogue: 0,{ass_time(cue['start'])},{ass_time(cue['end'])},Default,,55,230,320,,{{\\an2\\pos(470,1510)}}{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"cue_count": len(cues), "max_lines_per_caption": max_lines, "font_size_px": CAPTION_SIZE}


def voice_auditions(out_dir: Path, pipelines: dict[str, Any], voice_paths: dict[str, str], pocket_audition_path: Path, kokoro_revision: str) -> dict[str, Any]:
    tests = [
        ("ja", "jf_alpha", "皆さんは、琉球大学の学生をどれくらい知っていますか？"),
        ("ja", "jf_tebukuro", "皆さんは、琉球大学の学生をどれくらい知っていますか？"),
        ("ja", "jm_kumo", "皆さんは、琉球大学の学生をどれくらい知っていますか？"),
        ("en", "af_bella", "How well do you know university students in Japan?"),
        ("en", "af_nicole", "How well do you know university students in Japan?"),
        ("en", "am_michael", "How well do you know university students in Japan?"),
        ("en", "am_fenrir", "How well do you know university students in Japan?"),
    ]
    report: dict[str, Any] = {
        "model": "hexgrad/Kokoro-82M",
        "revision": kokoro_revision,
        "model_license": "Apache-2.0",
        "official_model_card": "https://huggingface.co/hexgrad/Kokoro-82M",
        "voice_roster": "https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md",
        "samples": [],
    }
    for language, voice, text in tests:
        audio, _, _ = synthesize_lines(pipelines[language], [text], voice_paths[voice], speed=1.05)
        audio, metrics = normalize_voice(audio)
        path = out_dir / "voice-auditions" / f"{language}-{voice}.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(path, audio, SAMPLE_RATE, subtype="PCM_16")
        report["samples"].append({"language": language, "voice": voice, "text": text, "file": str(path.relative_to(out_dir)), **metrics})
    if pocket_audition_path.is_file():
        text = "皆さんは、りゅうきゅう大学の学生をどれくらい知っていますか？"
        audio, sample_rate = sf.read(pocket_audition_path, dtype="float32")
        if sample_rate != SAMPLE_RATE:
            raise RuntimeError(f"Pocket TTS audition has unexpected sample rate: {sample_rate}")
        audio, metrics = normalize_voice(audio)
        path = out_dir / "voice-auditions" / "ja-pocket-male_01.wav"
        sf.write(path, audio, SAMPLE_RATE, subtype="PCM_16")
        report["samples"].append({"language": "ja", "voice": "Pocket TTS synthetic male_01", "text": text, "file": str(path.relative_to(out_dir)), **metrics})
        report["alternative_voice"] = {
            "model": "takuma104/pocket-tts-ja-cc",
            "revision": "6bfc869a67f0a58fef45349d7f24c741c7ebb58c",
            "license": "CC BY 4.0",
            "voice_prompt": "synthetic male_01, generated by Irodori-TTS-v4.1-Small; not a real person",
            "attribution": "Japanese Pocket TTS by takuma104, based on Kyutai Pocket TTS; CC BY 4.0. Synthetic male_01 prompt generated with Irodori-TTS-v4.1-Small.",
            "source": "https://huggingface.co/takuma104/pocket-tts-ja-cc",
        }
    (out_dir / "voice-auditions.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def build_prosody_comparisons(out_dir: Path, items: list[dict[str, Any]], pipelines: dict[str, Any], voice_paths: dict[str, str], pocket_assets_dir: Path) -> dict[str, Any]:
    root = out_dir / "voice-comparisons"
    root.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"sample_seconds_max": 15, "voices": []}
    candidate_speeds = {"en-female": [0.82, 0.85, 0.88, 0.90], "en-male": [0.85, 0.88, 0.90, 0.93]}
    baseline_dir = ASSETS.parent / "v2-reference-audio"
    for item in items:
        campaign = item["id"]
        folder = root / campaign
        folder.mkdir(parents=True, exist_ok=True)
        baseline_path = baseline_dir / f"{campaign}.wav"
        baseline, baseline_rate = sf.read(baseline_path, dtype="float32")
        if baseline_rate != SAMPLE_RATE:
            raise RuntimeError(f"V2 reference audio sample rate mismatch: {baseline_path}")
        baseline = baseline[:15 * SAMPLE_RATE]
        baseline_out = folder / "A-v2-baseline.wav"
        sf.write(baseline_out, baseline, SAMPLE_RATE, subtype="PCM_16")
        sample_records = []

        def record_sample(label: str, path: Path, samples: np.ndarray) -> None:
            measured = analyze_audio(samples, SAMPLE_RATE, [{"start": 0.0, "end": len(samples) / SAMPLE_RATE}])
            measured.pop("f0_hz", None)
            measured.pop("rms_dbfs_50ms", None)
            sample_records.append({"variant": label, "file": path.name, **measured})

        record_sample("A-v2-baseline", baseline_out, baseline)
        selected_speed = 1.0 if item.get("voice_engine") == "pocket-tts-ja-cc" else float(item["script"][0]["prosody"]["speed"])
        trial_lines = []
        for value in item["script"][:3]:
            speech, caption = _line_text(value)
            trial_lines.append({"speech": speech, "caption": caption, "prosody": {"role": "comparison", "speed": selected_speed, "pause_after_seconds": 0.45, "gain_db": 0.0, "pitch_shift_semitones": 0.0, "emphasis_words": [], "emphasis_gain_db": 0.0}})
        audio, _, _ = synthesize_lines(
            pipelines[item["language"]], trial_lines,
            voice_paths[item["voice"]], speed=selected_speed,
            pocket_parts_dir=pocket_assets_dir if item.get("voice_engine") == "pocket-tts-ja-cc" else None,
            default_pause=0.45,
        )
        b_clip = audio[:15 * SAMPLE_RATE]
        b_path = folder / "B-slower-and-pauses.wav"
        sf.write(b_path, b_clip, SAMPLE_RATE, subtype="PCM_16")
        record_sample("B-slower-and-pauses", b_path, b_clip)
        expressive_lines = []
        for variant_value in item["script"][:3]:
            speech, caption = _line_text(variant_value)
            cfg = dict(variant_value.get("prosody", {})) if isinstance(variant_value, dict) else {}
            cfg["speed"] = selected_speed
            cfg["pause_after_seconds"] = float(cfg.get("pause_after_seconds", 0.45))
            cfg["pitch_shift_semitones"] = 0.0
            expressive_lines.append({"speech": speech, "caption": caption, "prosody": cfg})
        for label, boost in (("C1-role-prosody", 0.8), ("C2-stronger-emphasis", 1.6)):
            selected_lines = []
            for value in expressive_lines:
                copied = dict(value)
                props = dict(value["prosody"])
                props["emphasis_gain_db"] = boost
                copied["prosody"] = props
                selected_lines.append(copied)
            samples, _, _ = synthesize_lines(
                pipelines[item["language"]], selected_lines,
                voice_paths[item["voice"]], speed=selected_speed,
                pocket_parts_dir=pocket_assets_dir if item.get("voice_engine") == "pocket-tts-ja-cc" else None,
                default_pause=0.45,
            )
            c_clip = samples[:15 * SAMPLE_RATE]
            c_path = folder / f"{label}.wav"
            sf.write(c_path, c_clip, SAMPLE_RATE, subtype="PCM_16")
            record_sample(label, c_path, c_clip)
        tested_speeds = candidate_speeds.get(campaign, [])
        candidate_results = []
        for tested_speed in tested_speeds:
            candidate_lines = []
            for value in item["script"][:3]:
                speech, caption = _line_text(value)
                candidate_lines.append({"speech": speech, "caption": caption, "prosody": {"role": "speed-test", "speed": tested_speed, "pause_after_seconds": 0.45, "gain_db": 0.0, "pitch_shift_semitones": 0.0, "emphasis_words": [], "emphasis_gain_db": 0.0}})
            generated, cues, _ = synthesize_lines(pipelines[item["language"]], candidate_lines, voice_paths[item["voice"]], speed=tested_speed, default_pause=0.45)
            path = folder / f"speed-{tested_speed:.2f}.wav"
            clip = generated[:15 * SAMPLE_RATE]
            sf.write(path, clip, SAMPLE_RATE, subtype="PCM_16")
            record_sample(path.stem, path, clip)
            candidate_results.append({"speed": tested_speed, "file": path.name, "sample_duration_seconds": round(len(clip) / SAMPLE_RATE, 3), "speech_end_seconds": round(cues[-1]["end"], 3)})
        report["voices"].append({
            "campaign": campaign,
            "baseline_v2_reference": str(baseline_path.relative_to(ROOT)),
            "baseline_file": "A-v2-baseline.wav",
            "B": "B-slower-and-pauses.wav",
            "C1": "C1-role-prosody.wav",
            "C2": "C2-stronger-emphasis.wav",
            "selected_speed": selected_speed,
            "speed_candidates": candidate_results,
            "sample_audio_metrics": sample_records,
        })
    (root / "comparison-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def verify_video_qr(path: Path, expected_url: str) -> dict[str, Any]:
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        raise RuntimeError(f"Could not open finished video to verify QR: {path.name}")
    fps = capture.get(cv2.CAP_PROP_FPS) or FPS
    count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = count / fps
    detector = cv2.QRCodeDetector()
    decoded = ""
    phone_decoded = ""
    frame_time = 0.0
    for offset in (1.5, 2.0, 2.5, 3.0):
        frame_time = max(0.0, duration - offset)
        capture.set(cv2.CAP_PROP_POS_MSEC, frame_time * 1000)
        ok, frame = capture.read()
        if ok:
            decoded, _, _ = detector.detectAndDecode(frame)
            phone_frame = cv2.resize(frame, (360, 640), interpolation=cv2.INTER_AREA)
            phone_decoded, _, _ = detector.detectAndDecode(phone_frame)
            if decoded == expected_url and phone_decoded == expected_url:
                break
    capture.release()
    if decoded != expected_url:
        raise RuntimeError(f"Finished MP4 QR mismatch for {path.name}: {decoded!r}")
    if phone_decoded != expected_url:
        raise RuntimeError(f"Finished MP4 QR was not readable at 360x640 for {path.name}: {phone_decoded!r}")
    return {
        "campaign": path.stem,
        "decoded_url": decoded,
        "verified_from_finished_mp4": True,
        "smartphone_resolution": "360x640",
        "smartphone_decoded_url": phone_decoded,
        "frame_time_seconds": round(frame_time, 3),
    }


def make_review_contact_sheet(out_dir: Path, campaigns: list[dict[str, Any]]) -> Path:
    frames: list[list[Image.Image]] = []
    for label, offset in (("opening hook", 1.5), ("caption sample", 20.0), ("QR end card", None)):
        row = []
        for item in campaigns:
            path = out_dir / f"{item['id']}.mp4"
            capture = cv2.VideoCapture(str(path))
            fps = capture.get(cv2.CAP_PROP_FPS) or FPS
            duration = capture.get(cv2.CAP_PROP_FRAME_COUNT) / fps
            timestamp = duration - 2.0 if offset is None else offset
            capture.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000)
            ok, frame = capture.read()
            capture.release()
            if not ok:
                raise RuntimeError(f"Could not make visual review frame for {item['id']} ({label})")
            image = Image.fromarray(cv2.cvtColor(cv2.resize(frame, (270, 480)), cv2.COLOR_BGR2RGB))
            draw = ImageDraw.Draw(image)
            draw.rectangle((0, 0, 270, 34), fill=(0, 0, 0))
            draw.text((8, 8), f"{item['id']} | {label}", font=font(14, bold=True), fill="white")
            row.append(image)
        frames.append(row)
    sheet = Image.new("RGB", (1080, 1440), "#d9dee6")
    for row_index, row in enumerate(frames):
        for column_index, frame in enumerate(row):
            sheet.paste(frame, (column_index * 270, row_index * 480))
    path = out_dir / "review-contact-sheet.jpg"
    sheet.save(path, quality=92)
    return path


def write_bgm_comparison(out_dir: Path, speech_path: Path) -> dict[str, Any]:
    """Create a listening prototype only; repository music has no per-track rights record."""
    folder = out_dir / "bgm-comparison"
    folder.mkdir(parents=True, exist_ok=True)
    speech, rate = sf.read(speech_path, dtype="float32")
    if speech.ndim > 1:
        speech = speech.mean(axis=1)
    length = min(len(speech), 18 * rate)
    dry = speech[:length]
    dry_path = folder / "without-bgm.wav"
    sf.write(dry_path, dry, rate, subtype="PCM_16")
    track_path = ROOT / "assets" / "bgm" / "music" / "ambient_dream.wav"
    if not track_path.is_file():
        return {"available": False, "reason": "No local comparison track found."}
    music, music_rate = sf.read(track_path, dtype="float32")
    if music.ndim > 1:
        music = music.mean(axis=1)
    xp = np.linspace(0, len(music) - 1, num=max(1, round(len(music) * rate / music_rate)))
    music = np.interp(xp, np.arange(len(music)), music).astype(np.float32)
    music = np.resize(music, length)
    mixed = dry * 0.82 + music * 0.035
    peak = float(np.max(np.abs(mixed))) or 1.0
    mixed = mixed * min(0.95 / peak, 1.0)
    with_path = folder / "with-bgm-rights-unverified-preview.wav"
    sf.write(with_path, mixed, rate, subtype="PCM_16")
    (folder / "README.md").write_text(
        "This 18-second file pair is an internal listening comparison only. The repository's `core/bgm_picker.py` calls the music self-composed, but no per-track author/license provenance was found. The BGM mix is excluded from all V2 MP4s and must not be published until rights are documented.\n",
        encoding="utf-8",
    )
    return {"available": True, "without_bgm": dry_path.name, "with_bgm": with_path.name, "track": track_path.name, "relative_music_gain": 0.035, "production_use": False, "reason": "No per-track commercial rights/attribution record was available."}


def render_video(out_dir: Path, item: dict[str, Any], audio_path: Path, ass_path: Path, overlays: tuple[Path, Path, Path, Path], speech_duration: float) -> tuple[Path, float]:
    language = item["language"]
    gender = item["gender"]
    frames = [ASSETS / f"jp-{gender}-{i:02}.png" for i in range(1, 4)]
    for image in frames:
        if not image.is_file():
            raise FileNotFoundError(image)
    disclosure, qr_overlay, end_card, hook = overlays
    scene_images = [frames[0], frames[1], frames[2], frames[0], frames[1], frames[2], end_card]
    main_frames = math.ceil((speech_duration + QR_LEAD_SECONDS) * FPS)
    main_duration = main_frames / FPS
    total_duration = main_duration + END_SECONDS
    weights = np.asarray(SCENE_SECONDS, dtype=np.float64) / sum(SCENE_SECONDS)
    exact_frames = weights * main_frames
    frame_counts = np.floor(exact_frames).astype(int)
    remainder = main_frames - int(frame_counts.sum())
    for index in np.argsort(exact_frames - frame_counts)[::-1][:remainder]:
        frame_counts[index] += 1
    scene_durations = (frame_counts / FPS).tolist()
    scene_durations.append(END_SECONDS)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    for image, seconds in zip(scene_images, scene_durations):
        cmd += ["-loop", "1", "-framerate", str(FPS), "-t", str(seconds), "-i", str(image)]
    audio_index = len(scene_images)
    cmd += ["-i", str(audio_path), "-loop", "1", "-framerate", str(FPS), "-t", str(total_duration), "-i", str(disclosure)]
    disclosure_index = audio_index + 1
    cmd += ["-loop", "1", "-framerate", str(FPS), "-t", str(total_duration), "-i", str(qr_overlay)]
    qr_index = disclosure_index + 1
    cmd += ["-loop", "1", "-framerate", str(FPS), "-t", "3", "-i", str(hook)]
    hook_index = qr_index + 1

    graph = []
    for index, seconds in enumerate(scene_durations):
        graph.append(
            f"[{index}:v]scale=1080:1920:force_original_aspect_ratio=increase,"
            f"crop=1080:1920,zoompan=z='min(1.04,1+0.04*on/{seconds * FPS})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps={FPS},setsar=1[v{index}]"
        )
    labels = "".join(f"[v{i}]" for i in range(len(scene_images)))
    graph.append(f"{labels}concat=n={len(scene_images)}:v=1:a=0[base]")
    subtitle_file = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
    graph.append(f"[base]ass=filename='{subtitle_file}'[captioned]")
    graph.append(f"[{disclosure_index}:v]format=rgba[disc]")
    graph.append("[captioned][disc]overlay=0:0:shortest=1[branded]")
    graph.append(f"[{qr_index}:v]format=rgba[qr]")
    graph.append(f"[branded][qr]overlay=0:0[qr_safe]")
    graph.append(f"[{hook_index}:v]format=rgba[hook]")
    graph.append("[qr_safe][hook]overlay=0:0:enable='between(t,0,3)'[withhook]")
    output = out_dir / f"{item['id']}.mp4"
    cmd += [
        "-filter_complex", ";".join(graph),
        "-map", "[withhook]", "-map", f"{audio_index}:a:0",
        "-af", f"apad=pad_dur={total_duration},loudnorm=I=-16:LRA=11:TP=-1.5",
        "-t", str(total_duration), "-r", str(FPS),
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
        str(output),
    ]
    subprocess.run(cmd, check=True)
    return output, total_duration


def probe_video(path: Path) -> dict[str, Any]:
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,size:stream=codec_type,codec_name,width,height,sample_rate,channels,r_frame_rate",
        "-of", "json", str(path),
    ], text=True)
    probe = json.loads(raw)
    video = next((s for s in probe["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in probe["streams"] if s["codec_type"] == "audio"), None)
    duration = float(probe["format"]["duration"])
    if not video or (video["width"], video["height"]) != (1080, 1920) or video["codec_name"] != "h264":
        raise RuntimeError(f"Bad video stream: {path.name}")
    if not audio or audio["codec_name"] != "aac":
        raise RuntimeError(f"Missing AAC audio stream: {path.name}")
    if video.get("r_frame_rate") != "30/1":
        raise RuntimeError(f"Expected 30 fps: {path.name} has {video.get('r_frame_rate')}")
    if not 35 <= duration <= 65:
        raise RuntimeError(f"Duration outside natural short-form bounds: {path.name} {duration}")
    if path.stat().st_size < 100_000:
        raise RuntimeError(f"Suspiciously small output: {path.name}")
    loudness_raw = subprocess.check_output([
        "ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
        "-af", "loudnorm=I=-16:LRA=11:TP=-1.5:print_format=json",
        "-f", "null", "-",
    ], stderr=subprocess.STDOUT, text=True)
    matches = re.findall(r"\{\s*\"input_i\".*?\}", loudness_raw, re.DOTALL)
    loudness = json.loads(matches[-1]) if matches else {}
    return {
        "file": path.name,
        "bytes": path.stat().st_size,
        "sha256": digest(path),
        "duration_seconds": round(duration, 3),
        "width": video["width"],
        "height": video["height"],
        "video_codec": video["codec_name"],
        "audio_codec": audio["codec_name"],
        "audio_sample_rate": audio.get("sample_rate"),
        "audio_channels": audio.get("channels"),
        "final_mp4_loudness": {
            "integrated_lufs": float(loudness["input_i"]) if loudness.get("input_i") not in (None, "-inf") else None,
            "true_peak_dbtp": float(loudness["input_tp"]) if loudness.get("input_tp") not in (None, "-inf") else None,
            "target_i_lufs": -16.0,
            "target_tp_dbtp": -1.5,
        },
        "frame_rate": video.get("r_frame_rate"),
    }


def analyze_audio(audio: np.ndarray, sample_rate: int, cues: list[dict[str, Any]]) -> dict[str, Any]:
    import parselmouth
    import pyloudnorm as pyln
    from scipy.signal import resample_poly

    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    sound = parselmouth.Sound(samples, sampling_frequency=sample_rate)
    pitch = sound.to_pitch(time_step=0.01, pitch_floor=65, pitch_ceiling=500)
    f0 = pitch.selected_array['frequency']
    times = pitch.xs()
    voiced = np.isfinite(f0) & (f0 > 0)
    f0_values = f0[voiced]
    meter = pyln.Meter(sample_rate)
    lufs = float(meter.integrated_loudness(samples))
    oversampled = resample_poly(samples, 4, 1)
    true_peak = float(np.max(np.abs(oversampled)))
    frame = max(1, round(sample_rate * 0.05))
    blocks = samples[:len(samples) // frame * frame].reshape(-1, frame)
    rms = np.sqrt(np.mean(blocks * blocks, axis=1)) if len(blocks) else np.array([], dtype=np.float32)
    rms_db = 20 * np.log10(np.maximum(rms, 1e-7))
    pcm16 = np.clip(np.round(samples * 32767), -32768, 32767).astype(np.int16)
    clip_count = int(np.count_nonzero(np.abs(pcm16.astype(np.int32)) >= 32767))
    silence_mask = np.ones(len(samples), dtype=bool)
    for cue in cues:
        left = max(0, min(len(samples), round(float(cue["start"]) * sample_rate)))
        right = max(left, min(len(samples), round(float(cue["end"]) * sample_rate)))
        silence_mask[left:right] = False
    gaps = samples[silence_mask]
    gap_rms = float(np.sqrt(np.mean(gaps * gaps))) if len(gaps) else 0.0
    gap_peak = float(np.max(np.abs(gaps))) if len(gaps) else 0.0
    if len(f0_values):
        p10, median, p90 = np.percentile(f0_values, [10, 50, 90]).tolist()
        semitone_span = 12 * math.log2(max(p90, 1e-6) / max(p10, 1e-6))
    else:
        p10 = median = p90 = semitone_span = None
    return {
        "duration_seconds": round(len(samples) / sample_rate, 3),
        "sample_rate_hz": sample_rate,
        "lufs_integrated": round(lufs, 2),
        "true_peak_dbtp_4x": round(20 * math.log10(max(true_peak, 1e-9)), 2),
        "pcm16_clipped_sample_count": clip_count,
        "interphrase_silence_rms_dbfs": round(20 * math.log10(max(gap_rms, 1e-9)), 2),
        "interphrase_silence_peak_dbfs": round(20 * math.log10(max(gap_peak, 1e-9)), 2),
        "f0_hz": [{"time_seconds": round(float(t), 3), "hz": round(float(v), 2) if keep else None} for t, v, keep in zip(times, f0, voiced)],
        "f0_median_hz": round(float(median), 2) if median is not None else None,
        "f0_p10_hz": round(float(p10), 2) if p10 is not None else None,
        "f0_p90_hz": round(float(p90), 2) if p90 is not None else None,
        "f0_p10_p90_semitone_span": round(float(semitone_span), 2) if semitone_span is not None else None,
        "rms_dbfs_50ms": [{"time_seconds": round(index * 0.05, 3), "dbfs": round(float(value), 2)} for index, value in enumerate(rms_db)],
        "silence_frame_count_below_minus_50_dbfs": int(np.count_nonzero(rms_db < -50)),
        "silence_duration_below_minus_50_dbfs_seconds": round(float(np.count_nonzero(rms_db < -50) * 0.05), 3),
    }


def write_audio_graphs(out_dir: Path, videos: list[dict[str, Any]]) -> dict[str, str]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    analysis = out_dir / "audio-analysis"
    analysis.mkdir(parents=True, exist_ok=True)
    f0_path = analysis / "f0-comparison.png"
    rms_path = analysis / "rms-energy-comparison.png"
    fig, axes = plt.subplots(4, 1, figsize=(14, 12), sharex=False)
    for axis, video in zip(axes, videos):
        series = video["audio_analysis"]["f0_hz"]
        axis.plot([p["time_seconds"] for p in series], [p["hz"] if p["hz"] is not None else np.nan for p in series], linewidth=0.8)
        axis.set_title(video["campaign"])
        axis.set_ylabel("F0 (Hz)")
        axis.grid(True, alpha=0.25)
    axes[-1].set_xlabel("Time (s)")
    fig.suptitle("Version 2.1 fundamental frequency by voice")
    fig.tight_layout()
    fig.savefig(f0_path, dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(4, 1, figsize=(14, 12), sharex=False)
    for axis, video in zip(axes, videos):
        series = video["audio_analysis"]["rms_dbfs_50ms"]
        axis.plot([p["time_seconds"] for p in series], [p["dbfs"] for p in series], linewidth=0.8)
        axis.set_title(video["campaign"])
        axis.set_ylabel("RMS (dBFS)")
        axis.grid(True, alpha=0.25)
    axes[-1].set_xlabel("Time (s)")
    fig.suptitle("Version 2.1 50 ms RMS energy by voice")
    fig.tight_layout()
    fig.savefig(rms_path, dpi=150)
    plt.close(fig)
    return {"f0": str(f0_path.relative_to(out_dir)), "rms_energy": str(rms_path.relative_to(out_dir))}


def verify_urls(base: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results = []
    retrieved_at = dt.datetime.now(dt.timezone.utc).isoformat()
    for item in items:
        url = f"{base}?lang={item['language']}&campaign={item['id']}"
        request = urllib.request.Request(url, headers={"User-Agent": "survey-video-build/1.0"})
        record: dict[str, Any] = {
            "campaign": item["id"], "url": url, "http_status": None,
            "intake": "UNKNOWN", "environment": None,
            "operator_configured": None, "contact_configured": None,
            "retention_configured": None, "status_retrieved_at": retrieved_at,
        }
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                body = response.read(256_000).decode("utf-8", errors="replace")
                record["http_status"] = response.status
            match = re.search(
                r'<script[^>]+id=["\']survey-config["\'][^>]*>(.*?)</script>',
                body, re.IGNORECASE | re.DOTALL,
            )
            if not match:
                results.append(record)
                continue
            public_config = json.loads(html.unescape(match.group(1)))
            enabled = public_config.get("enabled")
            record.update({
                "intake": "OPEN" if enabled is True else "CLOSED" if enabled is False else "UNKNOWN",
                "environment": public_config.get("environment"),
                "operator_configured": bool(str(public_config.get("operator", "")).strip()),
                "contact_configured": bool(str(public_config.get("contact", "")).strip()),
                "retention_configured": bool(str(public_config.get("retentionDays", "")).strip()),
            })
        except Exception as exc:
            record["status_error"] = type(exc).__name__
        results.append(record)
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "survey-campaign-v2.1")
    parser.add_argument("--config", type=Path, default=ROOT / "campaign" / "survey_ads_v2_1.json")
    parser.add_argument("--pocket-assets-dir", type=Path, default=ROOT / "output" / "survey-campaign-v2.1" / "pocket-tts-ja")
    args = parser.parse_args()
    out_dir = args.out.resolve()
    if out_dir.exists() and any(out_dir.iterdir()):
        raise RuntimeError(f"Refusing to overwrite an existing versioned output directory: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ASSETS, out_dir / "presenters", dirs_exist_ok=True)
    shutil.copy2(ASSETS.parent / "licenses.md", out_dir / "licenses.md")
    config_path = args.config.resolve()
    shutil.copy2(config_path, out_dir / "survey_ads.json")
    repro_dir = out_dir / "reproduction-source"
    repro_dir.mkdir(parents=True, exist_ok=True)
    for source in (
        ROOT / "scripts" / "generate_survey_ads.py",
        ROOT / "scripts" / "generate_pocket_jp_voice.py",
        ROOT / "scripts" / "archive_survey_campaign_versions.py",
        ROOT / "campaign" / "survey_ads_v2_1.json",
        ROOT / "requirements-video.txt",
        ROOT / "requirements-pocket-tts.txt",
        ROOT / ".github" / "workflows" / "build-survey-campaign-videos.yml",
        ROOT / "assets" / "survey-campaign" / "licenses.md",
    ):
        shutil.copy2(source, repro_dir / source.name)
    reference_dir = repro_dir / "v2-reference-audio"
    shutil.copytree(ASSETS.parent / "v2-reference-audio", reference_dir, dirs_exist_ok=True)
    data = json.loads(config_path.read_text(encoding="utf-8-sig"))
    campaigns = data["campaigns"]

    from huggingface_hub import snapshot_download
    from kokoro import KModel, KPipeline

    model_specs = data["models"]
    kokoro_spec = model_specs["kokoro"]
    kokoro_dir = Path(snapshot_download(
        repo_id=kokoro_spec["repo_id"],
        revision=kokoro_spec["revision"],
        allow_patterns=["config.json", "kokoro-v1_0.pth", "voices/*.pt"],
    ))
    kokoro_model = KModel(
        repo_id=kokoro_spec["repo_id"],
        config=str(kokoro_dir / "config.json"),
        model=str(kokoro_dir / "kokoro-v1_0.pth"),
    ).eval()
    pipelines = {"ja": KPipeline(lang_code="j", repo_id=kokoro_spec["repo_id"], model=kokoro_model),
                 "en": KPipeline(lang_code="a", repo_id=kokoro_spec["repo_id"], model=kokoro_model)}
    voice_names = {item["voice"] for item in campaigns}
    voice_names.update({"jf_tebukuro", "jm_kumo", "jf_alpha", "af_bella", "af_nicole", "am_michael", "am_fenrir"})
    voice_paths = {name: str(kokoro_dir / "voices" / f"{name}.pt") for name in voice_names}
    for voice_name, voice_path in voice_paths.items():
        if not Path(voice_path).is_file():
            raise FileNotFoundError(f"Pinned Kokoro voice file missing for {voice_name}: {voice_path}")
    pocket_assets_dir = args.pocket_assets_dir.resolve()
    pocket_audition_path = pocket_assets_dir / "audition.wav"
    pocket_manifest_path = pocket_assets_dir / "manifest.json"
    if not (pocket_assets_dir / "lines" / "00.wav").is_file() or not pocket_audition_path.is_file() or not pocket_manifest_path.is_file():
        raise FileNotFoundError(f"Pocket TTS outputs are missing from {pocket_assets_dir}")
    pocket_manifest = json.loads(pocket_manifest_path.read_text(encoding="utf-8"))
    voice_report = voice_auditions(out_dir, pipelines, voice_paths, pocket_audition_path, kokoro_spec["revision"])
    comparison_report = build_prosody_comparisons(out_dir, campaigns, pipelines, voice_paths, pocket_assets_dir)
    result: dict[str, Any] = {
        "version": "2.1",
        "status": "rendered",
        "models": {
            "kokoro": {key: kokoro_spec.get(key) for key in ("repo_id", "revision", "package", "license")},
            "pocket_tts": {key: model_specs["pocket_tts"].get(key) for key in ("repo_id", "revision", "package", "license")},
        },
        "prosody_comparisons": comparison_report,
        "pocket_tts_pcm_checks": pocket_manifest.get("pcm_conversion_checks", {}),
        "pocket_tts_pronunciation_inputs": [line["text"] for line in pocket_manifest.get("lines", [])],
        "qr_lead_seconds_target": QR_LEAD_SECONDS,
        "subtitle_font_size_px": CAPTION_SIZE,
        "opening_hook_visible_seconds": 3,
        "videos": [],
        "qr_checks": [],
        "survey_urls": [],
        "bgm_comparison": None,
        "posting_performed": False,
    }

    for item in campaigns:
        use_pocket = item.get("voice_engine") == "pocket-tts-ja-cc"
        audio, cues, speech_settings = synthesize_lines(
            pipelines[item["language"]], item["script"], voice_paths[item["voice"]], speed=1.06,
            pocket_parts_dir=pocket_assets_dir if use_pocket else None,
        )
        audio, audio_metrics = normalize_voice(audio)
        audio_path = out_dir / f"{item['id']}.wav"
        sf.write(audio_path, audio, SAMPLE_RATE, subtype="PCM_16")
        pcm_i16, pcm_rate = sf.read(audio_path, dtype="int16")
        pcm_clipped = int(np.count_nonzero(np.abs(pcm_i16.astype(np.int32)) >= 32767))
        if pcm_rate != SAMPLE_RATE or pcm_clipped:
            raise RuntimeError(f"PCM16 verification failed for {item['id']}: clipped={pcm_clipped}, rate={pcm_rate}")
        audio_analysis = analyze_audio(audio, SAMPLE_RATE, cues)
        srt_path = out_dir / f"{item['id']}.srt"
        write_srt(cues, srt_path)
        ass_path = out_dir / f"{item['id']}.ass"
        caption_layout = write_ass(cues, ass_path, item["language"])
        url = f"{data['survey_base']}?lang={item['language']}&campaign={item['id']}"
        overlays = make_overlays(out_dir / item["id"], url, item["language"])
        speech_duration = len(audio) / SAMPLE_RATE
        video, expected_duration = render_video(out_dir, item, audio_path, ass_path, overlays, speech_duration)
        video_report = probe_video(video)
        speech_end = float(cues[-1]["end"])
        speech_only_seconds = sum(max(0.0, float(cue["end"]) - float(cue["start"])) for cue in cues)
        spoken_text = " ".join(_line_text(line)[0] for line in item["script"])
        speech_rate = (
            {"metric": "words_per_minute", "value": round(len(re.findall(r"\b[\w'-]+\b", spoken_text)) / max(speech_only_seconds, 1e-6) * 60, 1)}
            if item["language"] == "en" else
            {"metric": "characters_per_minute", "value": round(len(re.sub(r"\s", "", spoken_text)) / max(speech_only_seconds, 1e-6) * 60, 1)}
        )
        qr_start = expected_duration - END_SECONDS
        if speech_end > qr_start:
            raise RuntimeError(f"Speech is truncated by the end card: {item['id']}")
        qr_lead_actual = qr_start - speech_end
        if not 0.5 <= qr_lead_actual <= 1.5:
            raise RuntimeError(f"Unexpected audio-to-QR gap for {item['id']}: {qr_lead_actual:.3f}s")
        result["qr_checks"].append(verify_video_qr(video, url))
        result["videos"].append({
            "campaign": item["id"],
            "title": item["title"],
            "description": item["description"],
            "survey_url": url,
            "profile_url": f"{data['survey_base']}?lang={item['language']}&campaign={data['profile_campaigns'][item['language']]}",
            "voice": "Pocket TTS synthetic male_01" if use_pocket else item["voice"],
            "model": {
                "repo_id": model_specs["pocket_tts"]["repo_id"] if use_pocket else kokoro_spec["repo_id"],
                "revision": model_specs["pocket_tts"]["revision"] if use_pocket else kokoro_spec["revision"],
                "package": model_specs["pocket_tts"]["package"] if use_pocket else kokoro_spec["package"],
                "license": model_specs["pocket_tts"]["license"] if use_pocket else kokoro_spec["license"],
                "voice_id": "synthetic male_01" if use_pocket else item["voice"],
            },
            "script_subtitles": str(srt_path.relative_to(out_dir)),
            "burned_subtitle_track": str(ass_path.relative_to(out_dir)),
            "caption_layout": caption_layout,
            "audio": str(audio_path.relative_to(out_dir)),
            "audio_metrics": audio_metrics,
            "audio_analysis": audio_analysis,
            "speech_settings": speech_settings,
            "speech_end_seconds": round(speech_end, 3),
            "speech_duration_seconds": round(speech_only_seconds, 3),
            "speech_rate": speech_rate,
            "audio_to_qr_gap_seconds": round(qr_lead_actual, 3),
            "speech_fits_before_end_card": speech_end <= qr_start,
            "end_card_duration_seconds": END_SECONDS,
            "qr_visible_from_seconds": round(qr_start, 3),
            **video_report,
        })
        print(f"Rendered {item['id']}: {video_report['duration_seconds']}s, {video_report['bytes']} bytes")

    result["survey_urls"] = verify_urls(data["survey_base"], campaigns)
    intake_states = {entry["intake"] for entry in result["survey_urls"]}
    result["survey_intake"] = next(iter(intake_states)) if len(intake_states) == 1 else "MIXED/UNKNOWN"
    status_by_campaign = {entry["campaign"]: entry for entry in result["survey_urls"]}
    for video in result["videos"]:
        video["survey_status"] = status_by_campaign.get(video["campaign"], {"intake": "UNKNOWN", "http_status": None})
    result["public_posting_allowed"] = False
    result["bgm_comparison"] = write_bgm_comparison(out_dir, out_dir / "jp-male.wav")
    result["audio_graphs"] = write_audio_graphs(out_dir, result["videos"])
    result["visual_review_contact_sheet"] = make_review_contact_sheet(out_dir, campaigns).name
    (out_dir / "quality-report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    state_summary = ", ".join(f"{entry['campaign']}={entry['intake']} (HTTP {entry['http_status']})" for entry in result["survey_urls"])
    posts = [
        "# Survey campaign post copy", "",
        f"Live intake status at build time: {state_summary}",
        "Do not publish until production intake is OPEN and the SNS accounts are verified.", "",
    ]
    for video in result["videos"]:
        posts.extend([
            f"## {video['campaign']}",
            "",
            f"Title: {video['title']}",
            "",
            video["description"],
            "",
            f"Video-specific QR URL: {video['survey_url']}",
            f"Common profile link (tracked as direct): {video['profile_url']}",
            "",
            "For YouTube Shorts, Instagram Reels, and TikTok, use the profile-link CTA; do not rely on the caption/description URL being clickable.",
            "",
        ])
    (out_dir / "post-copy.md").write_text("\n".join(posts), encoding="utf-8")
    lines = [
        "# Survey campaign Version 2.1 build",
        "",
        "All presenters are fictional AI-generated adults. No posting was performed.",
        f"Live intake state at build time: {result['survey_intake']}.",
        f"Status checks: {state_summary}",
        "",
        "## Output",
    ]
    for video in result["videos"]:
        lines.append(f"- {video['file']}: {video['duration_seconds']}s, {video['width']}x{video['height']}, H.264/AAC, {video['bytes']} bytes, SHA-256 {video['sha256']}.")
        lines.append(f"  - Video-specific survey QR: {video['survey_url']}")
        lines.append(f"  - Common profile link, tracked separately: {video['profile_url']}")
    lines += [
        "",
        "## Voice audition files",
        "",
        "Listen to voice-auditions/*.wav and compare jm_kumo with the Pocket TTS synthetic male_01 sample. V2 uses Pocket TTS for jp-male; the script spells Ryukyu University phonetically in speech while keeping kanji in captions.",
        "",
        "## Model revisions and audio processing",
        "",
        f"Kokoro revision: {kokoro_spec['revision']}. Pocket TTS revision: {model_specs['pocket_tts']['revision']}.",
        "The standard Kokoro speed control changes predicted duration. F0 and energy are generated internally; KPipeline does not expose direct controls for them. No pitch-shift post-processing was applied. Prosody differences use supported per-line speed, varied pauses, and a smooth gain envelope; comparison WAVs are provided.",
        "",
        "## Regenerate",
        "",
        "On Ubuntu with FFmpeg and Noto CJK fonts, install requirements-video.txt. Generate the Pocket TTS files in an isolated Python environment with requirements-pocket-tts.txt and scripts/generate_pocket_jp_voice.py, then run scripts/generate_survey_ads.py --config campaign/survey_ads_v2_1.json --out output/survey-campaign-v2.1 --pocket-assets-dir output/survey-campaign-v2.1/pocket-tts-ja.",
    ]
    (out_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()


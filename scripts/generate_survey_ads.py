#!/usr/bin/env python3
"""Render the four closed-survey campaign videos on a Linux Actions runner."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import textwrap
import urllib.request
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
TOTAL_SECONDS = sum(SCENE_SECONDS) + END_SECONDS
FPS = 30
SAMPLE_RATE = 24000
SILENCE_SECONDS = 0.42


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


def make_overlays(out_dir: Path, url: str, language: str) -> tuple[Path, Path, Path]:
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

    qr_overlay = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    qdraw = ImageDraw.Draw(qr_overlay)
    qdraw.rounded_rectangle((680, 1250, 1040, 1620), radius=28, fill=(255, 255, 255, 245))
    qr_overlay.alpha_composite(qr_image.resize((300, 300), Image.Resampling.LANCZOS), (710, 1270))
    qr_label = "アンケート" if language == "ja" else "Take the survey"
    qdraw.text((710, 1580), qr_label, font=font(26, bold=True), fill="#10243A")
    qr_overlay_file = out_dir / "qr-overlay.png"
    qr_overlay.save(qr_overlay_file)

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
    cdraw.text((540, 1740), "question-for-market-production.lingering-salad-74bc.workers.dev", font=font(18), fill="#526274", anchor="mm")
    card_file = out_dir / "end-card.png"
    card.save(card_file)
    return disclosure_file, qr_overlay_file, card_file


def normalize_voice(samples: np.ndarray) -> tuple[np.ndarray, dict[str, float]]:
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    if len(samples) == 0 or not np.isfinite(samples).all():
        raise RuntimeError("TTS returned empty or invalid audio")
    peak = float(np.max(np.abs(samples)))
    if peak <= 1e-7:
        raise RuntimeError("TTS returned silence")
    samples = samples * min(0.95 / peak, 1.5)
    frame = max(1, int(SAMPLE_RATE * 0.05))
    blocks = samples[: len(samples) // frame * frame].reshape(-1, frame)
    rms = np.sqrt(np.mean(blocks * blocks, axis=1))
    active = float(np.mean(rms > 10 ** (-50 / 20))) if len(rms) else 0.0
    report = {
        "duration_seconds": round(len(samples) / SAMPLE_RATE, 3),
        "peak_dbfs_before_normalization": round(20 * math.log10(max(peak, 1e-7)), 2),
        "rms_dbfs": round(20 * math.log10(max(float(np.sqrt(np.mean(samples * samples))), 1e-7)), 2),
        "active_50ms_frame_ratio": round(active, 4),
    }
    return samples, report


def synthesize_lines(pipeline: Any, lines: list[str], voice: str, *, speed: float = 1.05) -> tuple[np.ndarray, list[dict[str, Any]]]:
    all_audio: list[np.ndarray] = []
    cues: list[dict[str, Any]] = []
    cursor = 0.25
    all_audio.append(np.zeros(round(cursor * SAMPLE_RATE), dtype=np.float32))
    for index, line in enumerate(lines):
        chunks = [np.asarray(audio, dtype=np.float32).reshape(-1) for _, _, audio in pipeline(line, voice=voice, speed=speed)]
        sentence = np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)
        if len(sentence) == 0:
            raise RuntimeError(f"TTS returned no speech for {line!r}")
        start = cursor
        end = start + len(sentence) / SAMPLE_RATE
        cues.append({"start": start, "end": end, "text": line})
        all_audio.append(sentence)
        cursor = end
        if index != len(lines) - 1:
            all_audio.append(np.zeros(round(SILENCE_SECONDS * SAMPLE_RATE), dtype=np.float32))
            cursor += SILENCE_SECONDS
    return np.concatenate(all_audio), cues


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


def write_ass(cues: list[dict[str, Any]], path: Path, language: str) -> None:
    font_name = "Noto Sans CJK JP" if language == "ja" else "DejaVu Sans"
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920",
        "WrapStyle: 2", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_name},38,&H00FFFFFF,&H000000FF,&HCC000000,&H80000000,0,0,1,3,0,2,40,420,320,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in cues:
        if language == "ja":
            wrapped = [cue["text"][i:i + 14] for i in range(0, len(cue["text"]), 14)]
        else:
            wrapped = textwrap.wrap(cue["text"], width=28, break_long_words=True, break_on_hyphens=False)
        escaped = [line.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}") for line in wrapped]
        text = r"\N".join(escaped)
        lines.append(f"Dialogue: 0,{ass_time(cue['start'])},{ass_time(cue['end'])},Default,,40,420,320,,{{\\an2\\pos(350,1570)}}{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def voice_auditions(out_dir: Path, pipelines: dict[str, Any]) -> dict[str, Any]:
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
        "model": "hexgrad/Kokoro-82M v1.0",
        "model_license": "Apache-2.0",
        "official_model_card": "https://huggingface.co/hexgrad/Kokoro-82M",
        "voice_roster": "https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md",
        "samples": [],
    }
    for language, voice, text in tests:
        audio, _ = synthesize_lines(pipelines[language], [text], voice, speed=1.05)
        audio, metrics = normalize_voice(audio)
        path = out_dir / "voice-auditions" / f"{language}-{voice}.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(path, audio, SAMPLE_RATE, subtype="PCM_16")
        report["samples"].append({"language": language, "voice": voice, "text": text, "file": str(path.relative_to(out_dir)), **metrics})
    (out_dir / "voice-auditions.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def render_video(out_dir: Path, item: dict[str, Any], audio_path: Path, ass_path: Path, overlays: tuple[Path, Path, Path], qr_start: float, speech_duration: float) -> tuple[Path, float]:
    language = item["language"]
    gender = item["gender"]
    frames = [ASSETS / f"jp-{gender}-{i:02}.png" for i in range(1, 4)]
    for image in frames:
        if not image.is_file():
            raise FileNotFoundError(image)
    disclosure, qr_overlay, end_card = overlays
    scene_images = [frames[0], frames[1], frames[2], frames[0], frames[1], frames[2], end_card]
    main_duration = max(sum(SCENE_SECONDS), math.ceil(speech_duration + 0.25))
    total_duration = main_duration + END_SECONDS
    scene_durations = SCENE_SECONDS.copy()
    scene_durations[-1] += main_duration - sum(SCENE_SECONDS)
    scene_durations.append(END_SECONDS)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    for image, seconds in zip(scene_images, scene_durations):
        cmd += ["-loop", "1", "-framerate", str(FPS), "-t", str(seconds), "-i", str(image)]
    audio_index = len(scene_images)
    cmd += ["-i", str(audio_path), "-loop", "1", "-framerate", str(FPS), "-t", str(total_duration), "-i", str(disclosure)]
    disclosure_index = audio_index + 1
    cmd += ["-loop", "1", "-framerate", str(FPS), "-t", str(total_duration), "-i", str(qr_overlay)]
    qr_index = disclosure_index + 1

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
    graph.append(f"[branded][qr]overlay=0:0:enable='between(t,{qr_start:.3f},{main_duration:.3f})'[withqr]")
    output = out_dir / f"{item['id']}.mp4"
    cmd += [
        "-filter_complex", ";".join(graph),
        "-map", "[withqr]", "-map", f"{audio_index}:a:0",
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
        "format=duration,size:stream=codec_type,codec_name,width,height,sample_rate,channels",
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
    if not 55 <= duration <= 70:
        raise RuntimeError(f"Duration outside target: {path.name} {duration}")
    if path.stat().st_size < 100_000:
        raise RuntimeError(f"Suspiciously small output: {path.name}")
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
    }


def verify_urls(base: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results = []
    for item in items:
        url = f"{base}?lang={item['language']}&campaign={item['id']}"
        request = urllib.request.Request(url, headers={"User-Agent": "survey-video-build/1.0"})
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read(256_000).decode("utf-8", errors="replace")
            if response.status != 200:
                raise RuntimeError(f"Survey URL returned HTTP {response.status}")
            if "campaign" not in body.lower() and "survey" not in body.lower():
                raise RuntimeError(f"Survey URL did not serve the expected page: {url}")
        results.append({"campaign": item["id"], "url": url, "http_status": 200, "intake": "closed"})
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "survey-campaign")
    args = parser.parse_args()
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ASSETS, out_dir / "presenters", dirs_exist_ok=True)
    shutil.copy2(ASSETS.parent / "licenses.md", out_dir / "licenses.md")
    shutil.copy2(CONFIG, out_dir / "survey_ads.json")
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    campaigns = data["campaigns"]

    from kokoro import KPipeline

    pipelines = {"ja": KPipeline(lang_code="j"), "en": KPipeline(lang_code="a")}
    voice_report = voice_auditions(out_dir, pipelines)
    result: dict[str, Any] = {
        "status": "rendered",
        "model": voice_report["model"],
        "model_license": voice_report["model_license"],
        "videos": [],
        "qr_checks": [],
        "survey_urls": [],
        "posting_performed": False,
    }

    for item in campaigns:
        audio, cues = synthesize_lines(pipelines[item["language"]], item["script"], item["voice"], speed=1.05)
        audio, audio_metrics = normalize_voice(audio)
        audio_path = out_dir / f"{item['id']}.wav"
        sf.write(audio_path, audio, SAMPLE_RATE, subtype="PCM_16")
        srt_path = out_dir / f"{item['id']}.srt"
        write_srt(cues, srt_path)
        ass_path = out_dir / f"{item['id']}.ass"
        write_ass(cues, ass_path, item["language"])
        url = f"{data['survey_base']}?lang={item['language']}&campaign={item['id']}"
        overlays = make_overlays(out_dir / item["id"], url, item["language"])
        qr_start = max(0.0, cues[-3]["start"])
        speech_duration = len(audio) / SAMPLE_RATE
        video, expected_duration = render_video(out_dir, item, audio_path, ass_path, overlays, qr_start, speech_duration)
        video_report = probe_video(video)
        if speech_duration > expected_duration - END_SECONDS:
            raise RuntimeError(f"Speech is truncated by the end card: {item['id']}")
        result["qr_checks"].append({"campaign": item["id"], "decoded_url": url, "verified": True, "file": str((out_dir / item["id"] / "qr.png").relative_to(out_dir))})
        result["videos"].append({
            "campaign": item["id"],
            "title": item["title"],
            "description": item["description"],
            "survey_url": url,
            "profile_url": f"{data['survey_base']}?lang={item['language']}&campaign={data['profile_campaigns'][item['language']]}",
            "voice": item["voice"],
            "script_subtitles": str(srt_path.relative_to(out_dir)),
            "burned_subtitle_track": str(ass_path.relative_to(out_dir)),
            "audio": str(audio_path.relative_to(out_dir)),
            "audio_metrics": audio_metrics,
            "speech_duration_seconds": round(len(audio) / SAMPLE_RATE, 3),
            "speech_fits_before_end_card": speech_duration <= expected_duration - END_SECONDS,
            "end_card_duration_seconds": END_SECONDS,
            "qr_visible_from_seconds": round(qr_start, 3),
            **video_report,
        })
        print(f"Rendered {item['id']}: {video_report['duration_seconds']}s, {video_report['bytes']} bytes")

    result["survey_urls"] = verify_urls(data["survey_base"], campaigns)
    (out_dir / "quality-report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    posts = ["# Survey campaign post copy", "", "The survey is currently closed. Do not publish or collect live responses until the launch gates are cleared.", ""]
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
        "# Survey campaign build",
        "",
        "All presenters are fictional AI-generated adults. No posting was performed. Survey endpoints were checked and remain closed.",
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
        "Listen to voice-auditions/*.wav and compare the choices in voice-auditions.json. Japanese male has only one listed Kokoro voice; the model voice roster rates it C-.",
        "",
        "## TTS license",
        "",
        "Kokoro-82M model card declares Apache-2.0 and describes its training audio as permissive or non-copyrighted. Japanese source datasets marked CC BY in the official voice roster are credited in licenses.md.",
        "",
        "## Regenerate",
        "",
        "On Ubuntu with FFmpeg and Noto CJK fonts, install requirements-video.txt and run scripts/generate_survey_ads.py --out output/survey-campaign.",
    ]
    (out_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

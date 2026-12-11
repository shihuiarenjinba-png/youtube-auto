# Bilingual survey campaign video production

This worktree builds four short-form survey ads from the approved campaign script, generated fictional presenter images, locally synthesized speech, subtitles, and campaign-specific QR codes. The survey is currently closed, and the workflow does not publish or upload to any social account.

## Inputs

- campaign/survey_ads.json: exact Japanese and English spoken lines, titles, captions, IDs, and closed-survey URLs.
- assets/survey-campaign/presenters/: three shots each for the same fictional adult woman and man. Each identity is reused for its JP and EN campaign variant.
- assets/survey-campaign/licenses.md: model and source attribution notes.

## Build

Push to codex/market-survey-ads-phase2 or dispatch the GitHub Actions workflow named “Build bilingual survey campaign videos.” The Linux runner installs FFmpeg, Noto CJK fonts, and the pinned Python requirements, then runs:

python scripts/generate_survey_ads.py --out output/survey-campaign

The runner produces MP4, WAV, SRT, QR PNGs, voice auditions, post copy, a SHA-256/ffprobe report, and a build log. The workflow uploads them as the survey-campaign-video-deliverables artifact. No API secrets are required.

## Voice choices and limitations

- Japanese: Kokoro jf_alpha for female; jm_kumo for male.
- English: Kokoro af_bella for female; am_michael for male.
- The build includes same-line auditions for alternate Kokoro voice presets. Japanese male has only one voice in the official roster, and that roster grades it C-. Review that audition before publication.
- Speech is synthesized on the GitHub Actions runner because the Windows Python 3.14 installation is unsupported by Kokoro 0.9.4. No paid TTS service or API is used.
- Music is intentionally omitted.

## Link behavior

The video QR uses its exact campaign ID: jp-female, jp-male, en-female, or en-male. The shared profile link uses campaign=direct and therefore remains distinct from all video QR traffic. The build decodes every generated QR and checks the corresponding HTTPS survey URL. The survey page is expected to remain closed; no response is submitted.

## Local environment note

Windows application control blocks the installed FFmpeg executable. The project does not change or bypass that control. Final MP4 assembly uses Ubuntu's packaged FFmpeg on the GitHub Actions runner.

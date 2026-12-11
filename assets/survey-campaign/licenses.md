# Survey video asset and model notes

## Fictional presenter images

- Six stills in assets/survey-campaign/presenters/ were generated for this campaign with OpenAI image generation.
- No reference photograph, real student likeness, university mark, or uploaded third-party image was supplied.
- OpenAI Terms state that, as between the user and OpenAI and to the extent permitted by law, the user owns the Output. This does not guarantee that an image is unique or clear all third-party rights. https://openai.com/policies/terms-of-use/
- The video discloses that the presenters are fictional AI-generated adults.

## Voice and TTS

- Kokoro-82M v1.0: Apache-2.0 model weights; official model card describes the training audio as permissively licensed or non-copyrighted. https://huggingface.co/hexgrad/Kokoro-82M
- Official voice roster: https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md
- Japanese female selected voice: jf_alpha.
- Japanese male selected voice: jm_kumo. The official roster rates this voice C- and points to the CC BY source kumonoito. Credit: “Kokoro-82M Japanese voice jm_kumo, trained using audio from Kumonoito (CC BY); source details are linked in the official Kokoro voice roster.”
- Japanese female audition voice jf_tebukuro is a CC BY source; it is included only for comparison. Credit: “Kokoro-82M Japanese voice jf_tebukuro, trained using audio from Tebukuro o Kai ni (CC BY); source details are linked in the official Kokoro voice roster.”
- English female selected voice: af_bella.
- English male selected voice: am_michael.
- Audio is synthesized locally on the GitHub Actions Linux runner, with no TTS API or paid subscription.
- Voice audition WAVs and per-voice metadata are included in the render artifact so the voice choice can be reviewed.

## Image and video processing

- Python image/video assembly uses Pillow, qrcode, OpenCV, Kokoro, and FFmpeg under their respective package licenses.
- FFmpeg is installed from the Ubuntu runner package repository; local Windows execution controls were not changed or bypassed.
- No background music is included.

## Important review

The model card permits commercial deployment of the model, but the Japanese male voice has a very small training sample and a low voice-roster quality grade. Listen to the included audition before any public use. No video is posted by the build.

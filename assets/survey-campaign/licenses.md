# Survey campaign media and model record

## Presenters and artwork

- The six presenter stills in `presenters/` were generated for this campaign with OpenAI image generation. No student photograph, real-person reference, university logo, or third-party uploaded image was used.
- The videos identify the presenters as fictional AI-generated adults and state that this is independent research, not a university-endorsed program.
- OpenAI terms: https://openai.com/policies/terms-of-use/. Output ownership is subject to applicable law and does not guarantee uniqueness or clear every third-party right.

## Version 1 voice record

- Version 1 Japanese male narration used Kokoro-82M voice `jm_kumo`.
- The V1 Kokoro model revision was not pinned in its original build record; the V1 files are kept intact as generated.
- The official Kokoro roster lists its CC BY training source and a low quality grade. Its source details and credit are in the [official voice roster](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md).
- This V1 voice record is retained for provenance only; later versions use the Pocket TTS male voice.

## Version 2 voice record

- V2 Japanese male narration switched to `takuma104/pocket-tts-ja-cc`, revision `6bfc869a67f0a58fef45349d7f24c741c7ebb58c`, under CC BY 4.0.
- V2 Japanese female and English voices used Kokoro-82M. That build did not record a pinned model commit; its generated audio/video files and hashes are retained as-is.
- The model card asks for attribution to takuma104 and the original Kyutai Pocket TTS. Its `male_01.wav` prompt is a synthetic fictional voice generated with Irodori-TTS-v4.1-Small, not a recording or clone of a real person.
- Required attribution: “Japanese Pocket TTS by takuma104, based on Kyutai Pocket TTS; CC BY 4.0. Synthetic male_01 voice prompt generated with Irodori-TTS-v4.1-Small.”
- Sources: https://huggingface.co/takuma104/pocket-tts-ja-cc ; https://github.com/kyutai-labs/pocket-tts ; https://creativecommons.org/licenses/by/4.0/.

## Version 2.1 voice record

- Japanese male remains Pocket TTS with the same pinned revision and required attribution above. Before PCM16 conversion, V2.1 peak-limits each generated line; it records peak/clipping and quantization measurements before and after conversion.
- Japanese female and both English voices use Kokoro-82M voices `jf_alpha`, `af_bella`, and `am_michael` respectively.
- V2.1 pins Kokoro model and voice files to revision `f3ff3571791e39611d31c381e3a41a3af07b4987`; the model weights are Apache-2.0. Model card: https://huggingface.co/hexgrad/Kokoro-82M.
- Kokoro implementation references: https://github.com/hexgrad/kokoro/blob/main/kokoro/model.py and https://github.com/hexgrad/kokoro/blob/main/kokoro/istftnet.py.
- Kokoro exposes a speed parameter that changes the duration prediction. F0 and energy are predicted internally; the standard `KPipeline` call does not expose direct per-word F0 or energy controls. V2.1 uses supported speed settings, varied pauses, and a smoothed gain envelope. No pitch-shift post-processing is applied.

## BGM

- BGM is excluded from V1, V2, and V2.1 publication MP4s. The repository labels one track self-composed, but there is no per-track author, project file, or license proof. The comparison preview remains rights-unverified and must not be published.

## Reproducibility and processing

- V2.1 records model revisions, voice IDs, per-line speech settings, generated WAV metrics, and final MP4 hashes in `quality-report.json`.
- Kokoro and Pocket TTS generation uses the pinned package/model versions from `survey_ads_v2_1.json` and the requirements files. FFmpeg, Pillow, OpenCV, qrcode, NumPy, SciPy, Praat-Parselmouth, matplotlib, and pyloudnorm retain their upstream licenses.
- No paid service or subscription is used.

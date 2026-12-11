# Hookyard models

Every model and weight file the engine runs, with its licence and source. Rule: **only licences that allow commercial use**. A permissive code licence is not enough; the weights and every helper model the pipeline downloads (face detectors, landmark models, face parsers) are checked too. Licences were read from the GitHub repos and Hugging Face model cards on 2026-12-10. This is an engineering record, not legal advice: the owner should re-read the licence pages before selling the product.

## Every model actually used (acceptance review, 2026-12-10)

| Where | Model | Licence | Source | Notes |
|---|---|---|---|---|
| Brain (hooks, scripts, claims reviewer), production | **Google Gemini** via the Gemini API, model from `HOOKYARD_GEMINI_MODEL` (default `gemini-3.5-flash-lite`, fallbacks in `HOOKYARD_GEMINI_FALLBACK_MODELS`) | Proprietary hosted model under the Gemini API Additional Terms of Service (free tier; the terms say free-tier content may be used to improve Google products: from memory, verify on the terms page) | https://ai.google.dev/gemini-api/terms | No weights downloaded. Only fictional demo briefs and the owner's brand kit are sent. Outputs are checked by the deterministic claims gate before and after the model's own review. |
| Edit: caption timing | **whisper.cpp** (pinned commit in `ci/m4_install_tools.sh`) with the **`ggml-base`** model (OpenAI Whisper base, converted to ggml) | whisper.cpp: MIT; Whisper weights: MIT | https://github.com/ggml-org/whisper.cpp , https://huggingface.co/ggerganov/whisper.cpp | CPU on the runner. Recognises the finished voice so captions follow the real timing. |
| Voice (product) | **Kokoro-82M** | Apache-2.0 (code and weights) | https://huggingface.co/hexgrad/Kokoro-82M | See "Voice" below. |
| Committed demo audio only (`render/demo/assets/*.flac`) | **Piper voice `en_US-lessac-medium`** run through **sherpa-onnx** 1.12.40 (`render/demo/make_speech.py`) | sherpa-onnx: Apache-2.0. Voice weights trained on the **Lessac Blizzard 2013** dataset, whose own licence applies: https://www.cstr.ed.ac.uk/projects/blizzard/2013/lessac_blizzard2013/license.html (linked from the voice's MODEL_CARD; the page could not be opened from the build workspace, so its terms are **not verified here**; treat the voice as not cleared for commercial use) | https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models (`vits-piper-en_US-lessac-medium.tar.bz2`) | Used ONLY for the placeholder test audio committed for CI and the M4 render proof (never in the product path, never posted). Hook K was re-generated on 2026-12-10 after its text was rewritten out of the first person. Replace these files with Kokoro audio before any of it is shown outside development. |
| Presenter faces | **Stable Diffusion XL base 1.0** (+ `madebyollin/sdxl-vae-fp16-fix` VAE) | CreativeML OpenRAIL++-M (commercial use allowed with use restrictions); VAE: MIT | https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0 | Run once (`gpu/app_faces.py`), pinned revision. |
| Talking presenter (product) | **MuseTalk 1.5** (default engine) | MIT (code and weights) plus helpers listed below | https://github.com/TMElyralab/MuseTalk | The engine the M8 rehearsal filmed with (Modal CPU). Since 2026-12-11 also the free CPU route on GitHub Actions runners (`local_musetalk`, `gpu/musetalk_local.py`): same pinned commit and weights, run in-process with torch 2.5.1 (CPU wheel), fp32. |
| Talking presenter, latent decoder of the free CPU route (default there) | **TAESD** (`madebyollin/taesd`, Tiny AutoEncoder for Stable Diffusion, 2.4 M parameters) | MIT | https://huggingface.co/madebyollin/taesd , https://github.com/madebyollin/taesd | Decodes MuseTalk's output latents instead of the sd-vae-ft-mse decoder: 3.5x cheaper per frame on the runner (measured, see PROGRESS "Free CPU presenter route"), very slightly softer and warmer; its colours are matched to the full decoder once per clip. `HOOKYARD_MUSETALK_DECODER=full` switches back. |
| Presenter faces on CPU (free route) | **Stable Diffusion XL base 1.0** + **sdxl-vae-fp16-fix**, run once on a GitHub Actions CPU runner (`ci/make_portrait.py`, presenter `h01`) | as above | as above | 704x1248, 12 steps DPM++ 2M Karras, UNet stored in bfloat16 and computed in fp32 layer by layer (diffusers layerwise casting) so it fits a 7 GB runner. The portrait and how it was made are in `assets/presenters/h01.{png,json}`; never regenerated per video. |
| Talking presenter, free CPU route WITH head motion (default free route since 2026-12-11, `local_motion`) | **Ampixa talkinghead** (`ampixa/talkinghead`, code commit `973b8d41`, weights revision `4b65dd2b`): distilled HuBERT audio encoder, one-step distilled Ditto motion model (LMDM), LivePortrait appearance / motion extractors, stitching network, distilled warp, and either the 2x-pruned "realtime" decoder (default) or Ditto's original SPADE decoder ("full") | Apache-2.0 code and weights (HF card `license: apache-2.0`; NOTICE credits Ditto Apache-2.0, LivePortrait MIT, S2G-MDDiffusion MIT, rotary-embedding-torch MIT, ConvNeXt-V2 code MIT) | https://github.com/Ampixa/talkinghead , https://huggingface.co/ampixa/talkinghead | See "Head-motion presenter (CPU)" below for the helper models and caveats. MediaPipe face landmarker replaces InsightFace. |
| Talking presenter (alternative) | **LatentSync 1.5** | Apache-2.0 code, CreativeML OpenRAIL++-M weights | https://github.com/bytedance/LatentSync | Deployed and bake-off tested; its SyncNet evaluator is used for measurement only. |
| Talking presenter (shortlisted, never run) | EchoMimic v1 accelerated | Apache-2.0 | https://github.com/antgroup/echomimic | Image build failed once; never ran. |
| Face landmarks | MediaPipe Face Mesh | Apache-2.0 | https://github.com/google-ai-edge/mediapipe | Framing and the detector swap for both presenter engines. |
| Face landmarks with pose (presenter crop of `local_motion`, and the bake-off measures) | MediaPipe **Face Landmarker** (`face_landmarker.task`, shipped in the talkinghead weights, `common/face_landmarker.task`) | Apache-2.0 | https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker | 478 landmarks, eye state and the face rotation matrix (head pose for `ci/presenter_metrics.py`). |

Results of the bake-off (measured numbers) are in `docs/PROGRESS.md` ("M3 notes") and `status/m3-bakeoff.json` on the `ci-status` branch.

## Head-motion presenter (CPU, free; checked 2026-12-11)

Why: the MuseTalk route redraws only the mouth of one still photo ("a photo with the mouth barely moving"). These engines
animate the whole head from the voice. Rule as above: code, weights and every helper model must allow commercial use;
no driving video of a real person (audio-driven motion only); the face stays a synthetic presenter.

| Engine | Code | Weights | Helper models | CPU cost (measured) | Verdict |
|---|---|---|---|---|---|
| **Ampixa talkinghead** (distilled Ditto + LivePortrait) | Apache-2.0 (NOTICE: Ditto Apache-2.0; LivePortrait, S2G-MDDiffusion, rotary-embedding-torch, ConvNeXt-V2 code: MIT) | Apache-2.0 (HF card). Students distilled from Ditto's released weights (Apache-2.0 repo); appearance / motion extractor, stitching and the full decoder are Ditto's / LivePortrait's own weights | MediaPipe Face Landmarker (Apache-2.0). No InsightFace, no BFM, no FLAME, no ConvNeXt-V2 ImageNet weights shipped | see PROGRESS "Presenter with head motion" | **Chosen** (`local_motion`, realtime renderer). |
| Ditto (Ant Group), original | Apache-2.0 | Apache-2.0 (LICENSE file in the HF repo; card has no tag) | Bundles InsightFace `det_10g.onnx` / `2d106det.onnx` (non-commercial) for the crop; the PyTorch path also ships MediaPipe `face_landmarker.task` and LivePortrait's `landmark203.onnx` | Its 45.5M warp + 55M SPADE decoder are heavier than talkinghead's "full" tier (which keeps the same decoder): 3x+ the realtime tier | **Not used directly**: talkinghead is the same model family with the InsightFace crop already replaced by MediaPipe and smaller networks; the "full" bake-off arm stands in for Ditto-class rendering quality. |
| LivePortrait (Kuaishou) | MIT | MIT (HF) | InsightFace detector + 106-point landmarks in the default pipeline (non-commercial); X-Pose for animals (not needed) | Same SPADE decoder as above | Needs a driving motion: used here only as the renderer inside talkinghead, never driven by video of a real person. |
| JoyVASA (JD Health) | MIT | per repo | LivePortrait renderer with InsightFace; audio encoder wav2vec2-base (Apache-2.0) or chinese-hubert-base; motion model trained on HDTF / CelebV-HQ (research datasets) | LivePortrait full decoder | **Not chosen**: InsightFace in the pipeline, same heavy decoder, training-data terms unclear. |
| ARTalk | MIT | MIT | Needs FLAME (`FLAME_with_eye.pt`), separate non-commercial-style registration licence | GPU-oriented | **Rejected**: FLAME licence. |
| SadTalker | Apache-2.0 "except third-party components" | MIT (HF) | Basel Face Model (3DMM, non-commercial research), GFPGAN enhancer optional | CPU possible, older, lower quality | **Rejected**: BFM dependency (as in the M3 review). |
| PC-Talk | - | - | - | - | Repository could not be read from the build workspace (not public under the name given); not evaluated. |
| Face restorers (GFPGAN / CodeFormer) | GFPGAN Apache-2.0 code but uses facexlib detectors trained with non-commercial data; CodeFormer S-Lab non-commercial licence | | | | **Not used**: CodeFormer is non-commercial; GFPGAN's helper models are unclear. No face restorer in the product path. |

Caveats on talkinghead, written down so the owner can judge: (1) its training record (TRAIN.md) lists open-licence
speech (LibriSpeech CC BY 4.0, OpenSLR 54 CC BY-SA 4.0, FLEURS CC BY 4.0) and 2,495 Creative Commons portraits whose
per-image list "was not kept"; (2) the teacher (Ditto) and LivePortrait were trained by their authors on research video
datasets; the released weights carry Apache-2.0 / MIT, which is what this rule checks, but dataset terms are not
re-licensed by a weight licence; (3) LivePortrait's motion extractor architecture comes from ConvNeXt-V2 (whose
ImageNet weights are CC-BY-NC); talkinghead ships LivePortrait's trained extractor weights, not the ImageNet ones.
None of these blocks commercial use under the published licences; the owner should still read them before selling.

## Voice (TTS, CPU)

| Model | Licence (code / weights) | Source | Verdict |
|---|---|---|---|
| **Kokoro-82M** (`kokoro` Python package, `misaki` G2P) | Apache-2.0 / Apache-2.0 | https://github.com/hexgrad/kokoro , https://huggingface.co/hexgrad/Kokoro-82M | **Chosen.** 82M parameters, runs faster than real time on a CPU (GitHub Actions runner, free). Many English voices (US and UK, women and men). The package returns per-token start/end times for English, so we get word timings without whisper.cpp. Needs `espeak-ng` only as a fallback for out-of-dictionary words. |
| Piper (OHF-Voice `piper1-gpl`) | GPL-3.0 code (the old MIT `rhasspy/piper` is archived) / per-voice licences, some non-commercial or unclear | https://github.com/OHF-Voice/piper1-gpl | Not chosen for the product. Fast, but GPL code and voice-by-voice licence checks; no word timings. **One Piper voice (`en_US-lessac-medium`, via sherpa-onnx, not the GPL code) did make the committed demo audio**: see the table above. |

Voices used (all ship with Kokoro-82M, Apache-2.0): `af_heart`, `af_bella`, `af_nicole`, `af_sarah`, `am_michael`, `am_fenrir`, `am_puck`, `am_eric`, `bf_emma`, `bf_isabella`, `bm_george`, `bm_fable`. The voice caster (`plugins/voice/caster.py`) maps a presenter to one of them deterministically, matched on the presenter's voice group (woman or man).

## Presenter faces (text-to-image, GPU, run once)

| Model | Licence | Source | Verdict |
|---|---|---|---|
| **Stable Diffusion XL base 1.0** (fp16 variant) | CreativeML OpenRAIL++-M (commercial use allowed, with use restrictions, e.g. no impersonation, no harm) | https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0 | **Chosen.** About 7 GB of fp16 weights, runs on a T4 (fp16, with the MIT-licensed `madebyollin/sdxl-vae-fp16-fix` VAE). Openly downloadable (no token). Prompts describe fictional adults only; no names, no "in the style of" a person. |
| FLUX.1-schnell | Apache-2.0 | https://huggingface.co/black-forest-labs/FLUX.1-schnell | Not chosen: gated on Hugging Face (needs a token we do not have), 12B parameters (too heavy for T4/L4 without offload). |
| Z-Image-Turbo | Apache-2.0 | https://huggingface.co/Tongyi-MAI/Z-Image-Turbo | Good candidate for a later face refresh (photoreal, 8 steps), but about 3x the weights of SDXL, which costs Volume storage. |
| SDXL-Turbo | Stability AI non-commercial research licence | https://huggingface.co/stabilityai/sdxl-turbo | **Rejected: non-commercial.** |

Every face is a generated person who does not exist. Faces are stored once in the Modal Volume and on the `samples` branch for review; the image model weights can be deleted afterwards to save storage.

## Talking presenter (audio-driven lip-sync / talking head, GPU)

| Model | Code licence | Weights licence | Helper models the pipeline downloads | T4/L4? | Verdict |
|---|---|---|---|---|---|
| **MuseTalk 1.5** (Tencent Music Lyra Lab) | MIT | MIT (HF card) | sd-vae-ft-mse (MIT), whisper-tiny (Apache-2.0/MIT), face-parsing BiSeNet `79999_iter.pth` (MIT repo; HF mirror tagged WTFPL), resnet18 (BSD, torchvision). Upstream also uses DWPose (Apache-2.0) via mmpose and an S3FD face detector; **we replace both with MediaPipe Face Mesh (Apache-2.0)** to avoid the mmcv build and an extra detector. | Yes (4 GB VRAM minimum per README; T4) | **Shortlisted.** Real-time on a V100 per the authors. Lip region only (no head motion): needs a base clip or a still portrait. |
| **LatentSync 1.5** (ByteDance) | Apache-2.0 | CreativeML OpenRAIL++-M (HF card; commercial use allowed with use restrictions) | sd-vae-ft-mse (MIT), whisper tiny (MIT). **Upstream inference detects faces with InsightFace `FaceAnalysis`, whose pretrained models are for non-commercial research only.** We replace that detector with MediaPipe Face Mesh (Apache-2.0); only three alignment points (two brow centres and the nose) are used, so the swap is small. | Yes: 8 GB for v1.5. Upstream enables fp16 only on compute capability 8+; we force fp16 on the T4 | **Shortlisted (with the detector swap).** Diffusion (20 steps), so slower than MuseTalk. LatentSync 1.6 (512 px) needs 18 GB: not on a T4. |
| **EchoMimic v1, accelerated** (Ant Group) | Apache-2.0 | Apache-2.0 per repo (HF card has no licence tag) | sd-image-variations-diffusers (CreativeML OpenRAIL-M, commercial allowed), sd-vae-ft-mse (MIT), whisper tiny (MIT), MTCNN from `facenet-pytorch` (MIT, weights in the package) | 16 GB tested (V100); T4 has 16 GB | **Shortlisted.** Portrait image in, talking head out (some expression and head motion). Diffusion, 6 steps with the accelerated weights. |
| SadTalker | Apache-2.0 "except third-party components" | MIT (HF) | Needs the Basel Face Model (3DMM) files, which are licensed for non-commercial research | Yes | **Rejected:** BFM dependency is non-commercial. |
| Hallo / Hallo2 / Hallo3 (Fudan) | MIT | MIT | InsightFace face analysis models (non-commercial research only) | A100 tested | **Rejected:** InsightFace dependency is deep in the pipeline (face embeddings), not a small swap; also A100-class. |
| Ditto (Ant Group) | Apache-2.0 | none tagged | InsightFace detector ONNX (non-commercial); TensorRT engines built for Ampere+ | A100 tested | **Rejected for now:** InsightFace dependency, TensorRT setup. |
| Wav2Lip | no licence file | trained on LRS2 | - | Yes | **Rejected:** README forbids any commercial use. |
| Sonic (Tencent), FLOAT (DeepBrain) | - | non-commercial (CC BY-NC variants) | - | - | **Rejected: non-commercial.** |
| EchoMimicV3, OmniAvatar, MultiTalk, InfiniteTalk, FantasyTalking, LongCat-Video-Avatar | Apache-2.0 / MIT | Apache-2.0 / MIT | Wan-video based | 1.3B to 14B video diffusion; L40S/A100 class, minutes per clip | **Not shortlisted:** licences fine, but too heavy for T4/L4 within a $3 budget. Revisit if the paid route or a bigger budget opens. |

## GPU choice

All GPU work runs on **NVIDIA T4** (Modal list price $0.000150/s). The Modal account refuses L4 functions until a payment method is added ("Please add a payment method to use L4 GPU functions", seen in the deploy on 2026-12-10), and the owner's rule is $0, so L4/A10 are out unless the owner adds a card. Images use Python 3.11 because Modal 1.7 no longer builds Python 3.10 images.

## Measurement helpers (CPU, in GitHub Actions)

| Tool | Licence | Used for |
|---|---|---|
| MediaPipe Face Mesh (`mediapipe==0.10.18` pip, model bundled) | Apache-2.0 | Mouth-opening track for the proxy sync score; face boxes for MuseTalk and LatentSync (in the product path too) |
| SyncNet evaluator from LatentSync (`eval/syncnet`, weights `auxiliary/syncnet_v2.model` = original SyncNet of Chung and Zisserman; face tracker S3FD `auxiliary/sfd_face.pth`) | Apache-2.0 code (LatentSync); SyncNet reference code MIT (joonson/syncnet_python); S3FD weights: research release | **Measurement only** (lip-sync confidence and offset in the bake-off). Not shipped in the product path; check its weight licences before using it in production QA |
| OpenCV, NumPy, soundfile | Apache-2.0 / BSD | Video and audio reading |
| FFmpeg (system package on the runner and in the images) | LGPL/GPL build from Debian/Ubuntu | Encoding; not distributed with the product |
| DejaVu Sans Bold (`fonts-dejavu-core`) | Bitstream Vera / DejaVu licence (free, redistribution allowed) | Captions, labels, spec-test notices and the typographic cutaway cards (`engine/hookyard_engine/media/cards.py`) |

## Rules applied to all generated media

- Presenter faces are synthetic, adult, and not modelled on any real or famous person.
- Every clip carries `ai_generated_presenter: true` in its metadata (MP4 `comment` tag plus the JSON sidecar); the edit stage (M4) burns a visible label.
- Scripts come from the fictional demo brand (`Fernwick Lamp Co (DEMO, fictional)`) and are spoken in presenter voice.

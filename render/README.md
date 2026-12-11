# render/

What the `render` slot uses to cut, caption and mix finished 9:16 videos (M4) and to swap the first 3 seconds (M5). CPU only: GitHub Actions runners, or this workspace for development. The code lives in `engine/hookyard_engine/media/` (helpers), `engine/hookyard_engine/departments/edit.py` and `variants.py` (the two departments) and `plugins/render/ffmpeg.py` (the plug-in; select with `HOOKYARD_RENDER=ffmpeg`).

## Tools

- ffmpeg 6.1 with libass (captions are ASS subtitles burned by ffmpeg; no HyperFrames overlay was needed, see `docs/PROGRESS.md`).
- whisper.cpp (`whisper-cli` + `ggml-base.bin`). Point the engine at it with `HOOKYARD_WHISPER_CLI` and `HOOKYARD_WHISPER_MODEL`. `ci/m4_install_tools.sh` builds the pinned commit and fetches the model; `m4-render.yml` caches the result.
- A bold sans font (DejaVu Sans Bold, `fonts-dejavu-core`), or set `HOOKYARD_FONT`.
- Python: pillow and numpy for rendering. The pure modules and their unit tests need neither.

## Brand kit settings the Edit stage reads (`brand_kits.extra`)

- `media`: `[{path, kind: image|video, tags: [...], label}]`, the brand's own product images and clips. Used as cutaways and picture-in-picture on the "point" beats. No media means no b-roll.
- `music`: `{enabled: false, volume_db: -22, tracks: [{id, path, title, mood, rights_confirmed: true}]}`. Off by default. Only tracks the brand uploaded and marked `rights_confirmed` are ever used. Nothing is bundled or downloaded.
- `label_position`: `top-left` (default), `top-center` or `top-right`. The "AI-generated presenter" label is always burned in while the presenter plug-in is an AI avatar.

## Demo inputs (`render/demo/`)

`script.json` (five beats with shot notes), `hooks.json` (20 alternative hooks), `assets/*.flac` (speech made once with an offline TTS, see `make_speech.py`) and `placeholder.py` (a cartoon "presenter" clip driven by the speech, and DEMO product images). All are synthetic and labelled. Any 9:16 mp4 plus a wav or flac can replace them.

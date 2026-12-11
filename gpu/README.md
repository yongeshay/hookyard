# gpu/

Modal apps for M3 (voice, presenter faces, talking presenter, file serving) plus the spend guard.

| File | What |
|---|---|
| `budget.py` | Spend guard: prices, cost estimate per container-second, the ledger (`status/modal-ledger.json` on `ci-status`), reserve/settle, per-run GPU-seconds budget. Pure Python, unit-tested. M3 cap: **$3**. |
| `capacity.py` | Measured seconds -> footage minutes and videos per week at a given credit. |
| `engines.py` | Which Modal app/class/GPU each talking-head engine uses; default engine for the plug-in. |
| `hk_modal.py` | Shared Volumes (`hookyard-weights`, `hookyard-data`), timeouts, image helpers. |
| `hk_media.py` | Shared media code: idle base clip from a portrait, encoding with the AI flag, MediaPipe face boxes, mouth opening. |
| `app_voice.py` | `hookyard-voice`: Kokoro-82M on a Modal CPU function (`modal_kokoro` plug-in). |
| `app_faces.py` | `hookyard-faces`: SDXL portraits of synthetic presenters, once, into `/data/presenters`. |
| `app_musetalk.py`, `app_latentsync.py`, `app_echomimic.py` | The bake-off engines: portrait + WAV in, 9:16 MP4 out. |
| `app_storage.py` | `hookyard-storage`: read-only web endpoint that serves stored files by unguessable token. |

Rules:
- GPU work runs on Modal, never Kaggle. All GPU classes use a **T4** (L4 needs a payment method on this account).
- Modal is only called from GitHub Actions (`modal-deploy.yml`, `m3-bakeoff.yml`), where `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` live.
- Every function has a timeout and `scaledown_window=2`. Every bake-off run reserves its worst case on the ledger first and refuses if the cap would be passed; each GPU call gets a timeout from the run's remaining GPU-seconds and is cancelled when it runs over.
- Weights are downloaded once by each app's CPU `prepare` function into the `hookyard-weights` Volume. Volume storage costs $0.09 per GiB-month, so unused engines' weights are deleted after the bake-off (`cleanup:<engine>` candidate).

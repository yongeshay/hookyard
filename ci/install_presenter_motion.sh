#!/usr/bin/env bash
# Python packages for the free CPU presenter route WITH head motion (gpu/motion_local.py, plugins/avatar/local_motion.py):
# Ampixa talkinghead at a pinned commit (Apache-2.0), installed without its own dependency list because that list pulls
# opencv-python AND opencv-contrib-python (two copies of cv2 next to the headless one the rest of the repo uses).
# Weights are not installed here: gpu.motion_local.ensure_weights() downloads them (about 170 MB, Hugging Face).
set -euo pipefail
pip install --quiet "torch==2.5.1" --index-url https://download.pytorch.org/whl/cpu
pip install --quiet "numpy==1.26.4" "scipy<1.15" "librosa==0.11.0" "onnxruntime>=1.20,<1.21" "mediapipe==0.10.18" \
  "einops==0.8.1" "imageio==2.36.1" "imageio-ffmpeg==0.5.1" "huggingface_hub==0.30.2" "soundfile==0.12.1" \
  "pillow<11" opencv-python-headless "psycopg[binary]>=3.1"
COMMIT=$(python3 -c "import sys; sys.path.insert(0, '.'); from gpu.motion_local import PKG_COMMIT; print(PKG_COMMIT)")
pip install --quiet --no-deps "ampixa-talkinghead @ git+https://github.com/Ampixa/talkinghead.git@${COMMIT}"
python3 -c "import ampixa_talkinghead, torch, mediapipe; print('talkinghead ok', torch.__version__, mediapipe.__version__)"

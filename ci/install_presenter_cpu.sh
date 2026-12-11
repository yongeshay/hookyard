#!/usr/bin/env bash
# Python packages for the free CPU presenter route (MuseTalk 1.5 in-process, ci/ and plugins/avatar/local_musetalk.py).
# Same pins as the Modal image (gpu/app_musetalk.py) except torch: CPU wheels for Python 3.12 start at 2.2.
set -euo pipefail
pip install --quiet "torch==2.5.1" "torchvision==0.20.1" --index-url https://download.pytorch.org/whl/cpu
pip install --quiet "diffusers==0.30.2" "accelerate==0.28.0" "transformers==4.39.2" "huggingface_hub==0.30.2" \
  "librosa==0.11.0" "einops==0.8.1" "omegaconf==2.3.0" "soundfile==0.12.1" "mediapipe==0.10.18" "numpy==1.26.4" \
  "pillow<11" opencv-python-headless "psycopg[binary]>=3.1"

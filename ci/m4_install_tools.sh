#!/usr/bin/env bash
# Builds whisper.cpp (pinned commit, portable CPU flags, only whisper-cli) and fetches the ggml-base model into $HK_TOOLS.
# m4-render.yml caches $HK_TOOLS, so this runs only when the cache is cold or this file changes.
set -euo pipefail
TOOLS="${HK_TOOLS:-$HOME/hk-tools}"
SHA="45acbbae461c975622bdb6093176b6ddabd1b9ff"
MODEL_SHA1="465707469ff3a37a2b9b8d8f89f2f99de7299dac"
mkdir -p "$TOOLS" && cd "$TOOLS"

if [ ! -x whisper.cpp/build/bin/whisper-cli ]; then
  rm -rf whisper.cpp && mkdir whisper.cpp && cd whisper.cpp
  git init -q && git remote add origin https://github.com/ggml-org/whisper.cpp
  if ! git fetch -q --depth 1 origin "$SHA"; then echo "pinned commit not fetchable, using the default branch"; git fetch -q --depth 1 origin HEAD; SHA=FETCH_HEAD; fi
  git checkout -q "$SHA"
  # not -march=native: the cache may be restored on a different CPU model
  cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=OFF -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON \
        -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF >/dev/null
  cmake --build build -j "$(nproc)" --config Release --target whisper-cli
  cd "$TOOLS"
fi

mkdir -p whisper.cpp/models
if ! echo "$MODEL_SHA1  whisper.cpp/models/ggml-base.bin" | sha1sum -c - >/dev/null 2>&1; then
  for attempt in 1 2 3; do
    curl -fsSL --retry 3 -o whisper.cpp/models/ggml-base.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin && break
    echo "model download attempt $attempt failed"; sleep 5
  done
  echo "$MODEL_SHA1  whisper.cpp/models/ggml-base.bin" | sha1sum -c -
fi
"$TOOLS/whisper.cpp/build/bin/whisper-cli" --help >/dev/null 2>&1 || { echo "whisper-cli does not run"; exit 1; }
echo "tools ready in $TOOLS"

"""Render one segment of a video (cut presenter pieces, b-roll, burned captions and label, voice, optional music) to
MPEG-TS, and join segments without re-encoding. Needs ffmpeg.

Why segments: the first 3 seconds (hook) and the rest (body) are encoded separately. A variant re-renders only the hook
segment and stream-copies the already-encoded body, so 20 variants cost 20 short renders, not 20 full ones. Every segment
starts on a key frame and ends on a frame boundary, and the cut falls in the pause between the hook and the next line.
"""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .broll import CUTAWAY_BOX, PIP_BOX, BrollItem, Placement
from .captions import Dialogue, build_ass
from .ffmpeg import MediaError, ffmpeg, need
from .safe import H, W
from .timeline import FPS, Piece

CRF = 23
MAXRATE = "5M"
FADE = 0.006   # seconds of fade at each end of a segment's audio, so a cut in the pause cannot click


@dataclass
class MusicMix:
    path: str
    volume_db: float
    offset_s: float = 0.0       # where in the track this segment starts
    duck_ratio: float = 8.0
    fade_in_s: float = 0.0      # soft edges where segments meet (hook end, body start) and at the end of the video
    fade_out_s: float = 0.0


@dataclass
class SegmentSpec:
    name: str
    presenter: str                          # presenter mp4 (any size; covered and cropped to 1080x1920)
    pieces: list[Piece]                     # presenter runs to concatenate; durations sum to the segment length
    voice: str                              # wav on the finished timeline (trimmed and loudness-normalised)
    start: float                            # segment start on that timeline
    duration: float                         # exact multiple of 1/FPS
    dialogues: list[Dialogue] = field(default_factory=list)   # captions and label, times relative to the segment
    broll: list[tuple[Placement, BrollItem]] = field(default_factory=list)   # times relative to the segment
    music: MusicMix | None = None
    fonts_dir: str | None = None
    framing: tuple[float, float, float] | None = None   # (face centre x, y as 0..1 of the presenter clip, extra zoom)


DRIFT = 0.05   # presenter shots are scaled 5% past the frame so a slow pan can move inside them


FACE_AT_Y = 0.34   # with a known face position, the face centre sits about a third of the way down the frame


def drift_crop(k: int, dur: float, cx: float = 0.5, cy: float = 0.5, framed: bool = False) -> str:
    """Slow drift across one presenter piece: lip-sync clips come from a still portrait, so the edit adds camera life on
    top of the engine's own idle motion. Direction changes with every piece; the move is about 1.25% of the frame width
    each way (about 27 px over the piece), so it reads as a handheld drift, not a pan shot. Cheap: a per-frame crop.
    With `framed`, the crop is centred on the face (cx, cy) instead of the middle, clamped to the picture."""
    d = max(dur, 0.2)
    sx, sy = ((1, -1), (-1, -1), (1, 1), (-1, 1))[k % 4]
    ramp = f"(2*min(t/{d:.3f},1)-1)"
    if framed:
        x = f"max(0,min(iw-ow,{cx:.4f}*iw-ow/2+{sx}*ow*0.0125*{ramp}))"
        y = f"max(0,min(ih-oh,{cy:.4f}*ih-oh*{FACE_AT_Y}+{sy}*oh*0.008*{ramp}))"
    else:
        x = f"(iw-ow)/2+{sx}*(iw-ow)/4*{ramp}"
        y = f"(ih-oh)/2+{sy}*(ih-oh)/4*{ramp}"
    return f"crop={W}:{H}:x='{x}':y='{y}'"


def _esc_path(p: str) -> str:
    return str(p).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def video_graph(spec: SegmentSpec, ass_path: str | None, n_inputs_before_broll: int = 2) -> tuple[list[str], str]:
    """Return (extra ffmpeg input args for b-roll, filter_complex ending in [v]). Input 0 is the presenter, input 1 the voice."""
    n = len(spec.pieces)
    parts = [f"[0:v]fps={FPS},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=30,split={n}" + "".join(f"[s{i}]" for i in range(n))]
    cx, cy, z0 = spec.framing or (0.5, 0.5, 1.0)
    for i, p in enumerate(spec.pieces):
        z = p.zoom * z0 * (1 + DRIFT)
        zw, zh = 2 * round(W * z / 2), 2 * round(H * z / 2)
        parts.append(f"[s{i}]trim=start={p.src_a:.4f}:end={p.src_b:.4f},setpts=PTS-STARTPTS,"
                     f"scale={zw}:{zh}:force_original_aspect_ratio=increase,{drift_crop(i + p.beat, p.dur, cx, cy, spec.framing is not None)},setsar=1[p{i}]")
    parts.append("".join(f"[p{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0,tpad=stop_mode=clone:stop_duration=1,format=yuv420p[base0]")
    inputs: list[str] = []
    cur = "base0"
    idx = n_inputs_before_broll
    for k, (pl, item) in enumerate(spec.broll):
        d = pl.end - pl.start
        if item.kind in ("image", "card"):
            inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{d:.3f}", "-i", item.path]
        else:
            inputs += ["-stream_loop", "-1", "-t", f"{d:.3f}", "-i", item.path]
        src = f"{idx}:v"
        if pl.mode == "card":
            # a full-frame typographic card made in code (media/cards.py): fades in and out over the presenter
            f = min(0.12, d / 4)
            chain = (f"[{src}]fps={FPS},scale={W}:{H},setsar=1,format=rgba,fade=t=in:st=0:d={f:.3f}:alpha=1,"
                     f"fade=t=out:st={max(0.0, d - f):.3f}:d={f:.3f}:alpha=1,setpts=PTS-STARTPTS+{pl.start:.3f}/TB[b{k}]")
            xy = "0:0"
        elif pl.mode == "cutaway":
            # whole product shot over a blurred copy of itself (no cropping of the brand's image)
            # the product sits inside broll.CUTAWAY_BOX (upper part of the frame), so the captions below never cover it
            bx0, by0, bx1, by1 = CUTAWAY_BOX
            bw, bh = bx1 - bx0, by1 - by0
            chain = (f"[{src}]fps={FPS},setsar=1,split=2[bs{k}][fs{k}];"
                     f"[bs{k}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=40:6,eq=brightness=-0.08[bg{k}];"
                     f"[fs{k}]scale={bw}:{bh}:force_original_aspect_ratio=decrease[fg{k}];"
                     f"[bg{k}][fg{k}]overlay={bx0}+({bw}-w)/2:{by0}+({bh}-h)/2:shortest=1,format=yuv420p,"
                     f"setpts=PTS-STARTPTS+{pl.start:.3f}/TB[b{k}]")
            xy = "0:0"
        else:   # picture in picture card, upper right, below the label and above the captions
            chain = (f"[{src}]fps={FPS},scale=340:452:force_original_aspect_ratio=increase,crop=340:452,pad=352:464:6:6:color=white,"
                     f"setsar=1,format=yuv420p,setpts=PTS-STARTPTS+{pl.start:.3f}/TB[b{k}]")
            xy = f"{PIP_BOX[0]}:{PIP_BOX[1]}"
        parts.append(chain)
        parts.append(f"[{cur}][b{k}]overlay={xy}:enable='between(t,{pl.start:.3f},{pl.end:.3f})':eof_action=pass[o{k}]")
        cur = f"o{k}"
        idx += 1
    if ass_path:
        fd = f":fontsdir='{_esc_path(spec.fonts_dir)}'" if spec.fonts_dir else ""
        parts.append(f"[{cur}]ass='{_esc_path(ass_path)}'{fd}[v]")
    else:
        parts.append(f"[{cur}]null[v]")
    return inputs, ";".join(parts)


def _music_fades(m: MusicMix, d: float) -> str:
    out = ""
    if m.fade_in_s > 0:
        out += f",afade=t=in:d={m.fade_in_s}"
    if m.fade_out_s > 0:
        out += f",afade=t=out:st={max(0.0, d - m.fade_out_s):.3f}:d={m.fade_out_s}"
    return out


def audio_graph(spec: SegmentSpec, music_input: int | None) -> str:
    d = spec.duration
    f = min(FADE, d / 4)
    voice = f"[1:a]apad=whole_dur={d:.4f},atrim=0:{d:.4f},asetpts=PTS-STARTPTS,afade=t=in:d={f},afade=t=out:st={d - f:.4f}:d={f}"
    if spec.music is None or music_input is None:
        return voice + ",aformat=sample_rates=48000:channel_layouts=stereo[a]"
    m = spec.music
    return (f"{voice},asplit=2[v1][v2];"
            f"[{music_input}:a]atrim=0:{d:.4f},asetpts=PTS-STARTPTS,volume={m.volume_db}dB{_music_fades(m, d)}[m0];"
            f"[m0][v1]sidechaincompress=threshold=0.02:ratio={m.duck_ratio}:attack=20:release=350[md];"
            f"[md][v2]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.89:level=0,aformat=sample_rates=48000:channel_layouts=stereo[a]")


def render_segment(spec: SegmentSpec, out_base: str | Path, workdir: str | Path) -> tuple[Path, Path]:
    """Encode the segment: video-only MPEG-TS (H.264, key frame first, exact frame count) plus a PCM wav of its audio.
    Audio is kept apart on purpose: AAC frames (1024 samples) never line up with video frames, so joining AAC segments
    leaves a gap or a duplicate packet at each join. The final file encodes the joined audio once instead."""
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    ass_path = None
    if spec.dialogues:
        ass_path = str(work / f"{spec.name}.ass")
        Path(ass_path).write_text(build_ass(spec.dialogues, _family(spec)), encoding="utf-8")
    broll_inputs, vgraph = video_graph(spec, ass_path)
    n_in = 2 + len(spec.broll)
    music_input = None
    music_args: list[str] = []
    if spec.music:
        music_args = ["-stream_loop", "-1", "-ss", f"{spec.music.offset_s:.3f}", "-i", spec.music.path]
        music_input = n_in
    graph = vgraph + ";" + audio_graph(spec, music_input)
    ts, wav = Path(f"{out_base}.ts"), Path(f"{out_base}.wav")
    dur = f"{spec.duration:.4f}"
    ffmpeg("-i", spec.presenter, "-ss", f"{spec.start:.4f}", "-t", f"{spec.duration + 0.5:.4f}", "-i", spec.voice, *broll_inputs, *music_args,
           "-filter_complex", graph,
           "-map", "[v]", "-t", dur, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", CRF, "-maxrate", MAXRATE, "-bufsize", "10M",
           "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", FPS, "-g", FPS, "-keyint_min", FPS, "-sc_threshold", 0, "-bf", 2, "-f", "mpegts", ts,
           "-map", "[a]", "-t", dur, "-c:a", "pcm_s16le", "-ar", 48000, "-ac", 2, wav)
    return ts, wav


def _family(spec: SegmentSpec) -> str:
    from .captions import find_font, font_family

    try:
        return font_family(find_font())
    except FileNotFoundError:
        return "DejaVu Sans"


def assemble(parts: list[tuple[str | Path, str | Path]], out_mp4: str | Path, *, comment: str = "", workdir: str | Path) -> Path:
    """Join (video .ts, audio .wav) segments into an mp4. Video is stream-copied (never re-encoded); the joined audio, which is
    sample-exact PCM, is encoded to AAC once, so there is no seam to click."""
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    stem = Path(out_mp4).stem
    vlist, alist = work / f"{stem}.video.txt", work / f"{stem}.audio.txt"
    vlist.write_text("".join(f"file '{Path(v).resolve()}'\n" for v, _ in parts))
    alist.write_text("".join(f"file '{Path(a).resolve()}'\n" for _, a in parts))
    meta = ["-metadata", f"comment={comment}"] if comment else []
    ffmpeg("-f", "concat", "-safe", 0, "-i", vlist, "-f", "concat", "-safe", 0, "-i", alist, "-map", "0:v", "-map", "1:a",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", 48000, "-movflags", "+faststart", *meta, out_mp4)
    return Path(out_mp4)


def packet_hashes(path: str | Path, stream: str = "v") -> list[str]:
    """md5 of every packet of the first video (or audio) stream, in order: used to prove copied bytes are identical."""
    done = subprocess.run([need("ffprobe"), "-v", "error", "-select_streams", f"{stream}:0", "-show_entries", "packet=data_hash",
                           "-show_data_hash", "MD5", "-of", "csv=p=0", str(path)], capture_output=True, timeout=300)
    if done.returncode != 0:
        raise MediaError("ffprobe could not hash packets")
    return [line.strip() for line in done.stdout.decode().splitlines() if line.strip()]


def caption_extents(dialogues: list[Dialogue], duration: float, workdir: str | Path, fps: int = 6) -> dict:
    """Draw the dialogues on a black frame and find where the pixels really are: {caption: bbox|None, label: bbox|None} in
    1080x1920 pixels. This is the ground truth for the safe-area gate (the geometry estimate only plans the layout)."""
    import numpy as np

    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    from .safe import NOTICE_KINDS
    out = {}
    for kind in ("caption", "label", *NOTICE_KINDS):
        ds = [d for d in dialogues if d.kind == kind]
        if not ds and kind in NOTICE_KINDS:
            continue                      # notices only appear in the result when the video has them
        if not ds:
            out[kind] = None
            continue
        ass = work / f"extent_{kind}.ass"
        from .captions import find_font, font_family
        ass.write_text(build_ass(ds, font_family(find_font())), encoding="utf-8")
        fd = str(Path(find_font()).parent)
        cmd = [need("ffmpeg"), "-v", "error", "-nostdin", "-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={fps}:d={duration:.3f}",
               "-vf", f"ass='{_esc_path(str(ass))}':fontsdir='{_esc_path(fd)}',scale={W // 2}:{H // 2},format=gray", "-f", "rawvideo", "-"]
        done = subprocess.run(cmd, capture_output=True, timeout=300)
        if done.returncode != 0:
            raise MediaError("caption extent render failed: " + done.stderr.decode()[-200:])
        frames = np.frombuffer(done.stdout, dtype=np.uint8).reshape(-1, H // 2, W // 2)
        lit = frames > 60
        rows = np.where(lit.any(axis=(0, 2)))[0]
        cols = np.where(lit.any(axis=(0, 1)))[0]
        out[kind] = None if rows.size == 0 else [int(cols[0]) * 2, int(rows[0]) * 2, int(cols[-1]) * 2 + 2, int(rows[-1]) * 2 + 2]
    return out

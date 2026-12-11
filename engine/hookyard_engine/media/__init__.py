"""Small helpers for the Edit and Variants departments: ffmpeg wrappers, timeline maths, captions, gates.

Pure modules (timeline, captions, safe, gates, broll, music, variantlog) need no ffmpeg and are unit tested in ci.yml.
Modules that run tools (ffmpeg, whisper, segment) are only exercised by the render tests and m4-render.yml.
"""

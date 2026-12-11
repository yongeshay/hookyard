PRESENTER BAKE-OFF - same synthetic portrait (h01), same ~8 seconds of voice (Kokoro bf_emma, the voice of the sample spec-test video).
Synthetic face (a generated person who does not exist). Internal test, never published, not affiliated with any brand.

Files (play them side by side, with sound):
  1  musetalk.mp4         the CURRENT route: MuseTalk redraws the mouth on a still photo
  2  motion-realtime.mp4  NEW route: whole head animated from the voice (talkinghead, realtime renderer)
  3  motion-full.mp4      NEW route with the bigger original decoder (sharper, about 3x the compute)
  <name>_spread.jpg = 12 frames across the clip; <name>_run.jpg = 6 consecutive frames of the face

Measured on the runner (PROXIES: they count movement, they do not judge whether it looks good):

                                   musetalk  motion-realtime      motion-full
head turn (yaw sd, deg)                0.09             1.56             1.46
head nod (pitch sd, deg)               0.19             1.73             1.56
head tilt (roll sd, deg)               0.35             1.13             1.18
blinks in 8 s                             0                0                1
mouth opening range                  0.0668           0.1652           0.1748
mouth vs voice r                       0.18            0.348            0.316
  chance level r                      0.068             0.06             0.07
face shape drift % (p95)               0.71             2.42             2.34
face shimmer (lower=calmer)            1.187            4.017            4.296
mouth sharpness vs photo               0.34             0.41             0.71
CPU s per video second                 35.6             54.3             99.4
file size (bytes)                    629527           432505           452870

How to read it: the current route barely moves the head (near-zero pose numbers) and never blinks;
the new route turns, nods and blinks like a person talking. 'mouth vs voice r' only says the mouth opens
when the voice is loud (0.3-0.6 is typical even for real video). Full numbers: status/presenter-ab.json on ci-status.
Runner minutes for this bake-off: 37.

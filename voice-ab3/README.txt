VOICE A/B SET, ROUND THREE - American women's voices, the sample brand's script (fictional Lumavale Skin Studio, never published)

Script: "Not sure where to start with your skincare routine? Most advice online is pretty generic. You want something that fits your own habits. At Lumavale, you share your routine and upload a few photos. Within 14 days, you get a personalized guide. It covers more than 40 skin checkpoints. Membership is yearly, and you can cancel anytime. You even get an updated guide each year. See how the guide works at lumavale.example"

How to listen: play the files in order at the same volume. All are levelled to the same loudness (-16 LUFS), 128 kbps mono MP3, no spoken labels.
Round one's complaint was 'silly accent' and 'robotic'. Round one's first voice (bf_emma) was British; every file here is an American woman.
Nobody on the team can hear audio. The numbers below describe the files; they do not say which one sounds better. Please tell us the letter you prefer
and any word that is read wrongly (the brand 'Lumavale', 'lumavale dot example').
Chatterbox files (C, D) carry Resemble AI's inaudible PerTh watermark, kept on. Their voice is a synthetic reference made by Kokoro (no real person's voice).
Gemini files (A, B) are made by Google's Gemini speech models on the free tier (see docs/MODELS.md for terms, preview status and the data-use note).

A-gemini-sulafat.mp3
  model:      Gemini TTS (Google, free tier) (gemini-3.8-flash-tts)
  voice:      Sulafat
  settings:   style note: warm, upbeat American woman in her late twenties talking to camera
  synthesis:  8 s wall, 1 request(s) to Gemini
  cost:       $0 on the free tier; paid price would be about $0.0056 for this clip
  length:     24.2 s, 178 words/min overall, 198 while speaking
  whisper.cpp heard the end as: "the guide works at lumavail example" (word error rate 0.027, 0.0 adjusted for brand and spelling)
  joins:      9 pauses; pitch jump across a pause median 8.57 st (max 13.84), loudness jump median 4.9 dB (max 16.9)
  MOS proxy:  not run
  listen for: A synthetic prebuilt voice steered by a written style note: check whether it sounds conversational rather than like an announcer, and whether pauses and the brand name 'Lumavale' are right.

B-gemini-aoede.mp3
  model:      Gemini TTS (Google, free tier) (gemini-3.8-flash-tts)
  voice:      Aoede
  settings:   same style note as A
  synthesis:  8 s wall, 1 request(s) to Gemini
  cost:       $0 on the free tier; paid price would be about $0.0053 for this clip
  length:     23.1 s, 187 words/min overall, 209 while speaking
  whisper.cpp heard the end as: "the guide works at lumavalay example" (word error rate 0.027, 0.027 adjusted for brand and spelling)
  joins:      9 pauses; pitch jump across a pause median 10.12 st (max 13.86), loudness jump median 7.8 dB (max 14.3)
  MOS proxy:  not run
  listen for: The same request with a second prebuilt voice: compare warmth and pacing with A.

C-chatterbox-female-calm.mp3
  model:      Chatterbox 500M (Resemble AI) on a synthetic Kokoro reference voice
  voice:      reference clip made from Kokoro af_heart
  settings:   calm (exaggeration 0.5, cfg_weight 0.4, temperature 0.75)
  synthesis:  256 s wall on AMD EPYC 9V45 96-Core Processor, 4 cores
  cost:       $0 (runs on a CPU)
  length:     26.1 s, 166 words/min overall, 200 while speaking
  whisper.cpp heard the end as: "the guide works at lumavail example" (word error rate 0.027, 0.0 adjusted for brand and spelling)
  joins:      8 pauses; pitch jump across a pause median 4.91 st (max 20.34), loudness jump median 4.5 dB (max 14.3)
  MOS proxy:  not run
  listen for: The model with the most pitch movement in round one, now in a woman's timbre: listen for a steady, unhurried read and whether the voice stays the same woman in every sentence.

D-chatterbox-female-lively.mp3
  model:      Chatterbox 500M (Resemble AI) on a synthetic Kokoro reference voice
  voice:      reference clip made from Kokoro af_heart
  settings:   lively (exaggeration 0.7, cfg_weight 0.3, temperature 0.8)
  synthesis:  199 s wall on AMD EPYC 9V45 96-Core Processor, 4 cores
  cost:       $0 (runs on a CPU)
  length:     25.4 s, 170 words/min overall, 208 while speaking
  whisper.cpp heard the end as: "the guide works at lumavalet example" (word error rate 0.027, 0.014 adjusted for brand and spelling)
  joins:      11 pauses; pitch jump across a pause median 3.05 st (max 7.12), loudness jump median 3.3 dB (max 15.2)
  MOS proxy:  not run
  listen for: The same voice more animated: bigger rises on the hook; listen for rushed words, odd stress or a change of voice between sentences.

E-kokoro-american.mp3
  model:      Kokoro-82M + read director
  voice:      af_heart
  settings:   natural (speed 1.0 everywhere, beats read as one text, no stress mark)
  synthesis:  31 s wall on AMD EPYC 9V45 96-Core Processor, 4 cores
  cost:       $0 (runs on a CPU)
  length:     28.6 s, 151 words/min overall, 186 while speaking
  whisper.cpp heard the end as: "the guide works at lumavail example" (word error rate 0.027, 0.0 adjusted for brand and spelling)
  joins:      11 pauses; pitch jump across a pause median 3.42 st (max 22.13), loudness jump median 6.1 dB (max 13.1)
  MOS proxy:  not run
  listen for: The cheap local baseline in the model card's top-graded American woman's voice at an even pace; round one's bf_emma was British: check whether the 'silly accent' is gone and whether the joins between beats are smooth.

SUMMARY (measured on the MP3s; 'spread' = standard deviation of pitch in semitones; 'jumps' = pitch/loudness change across pauses, median)
file                          secs  words/min  pitch Hz  spread  pauses>0.4s  jump st  jump dB  word errors (strict/adj)  MOS
A-gemini-sulafat               24.2        178       204    4.52            1     8.57      4.9     0.027 /0.0           -
B-gemini-aoede                 23.1        187       204    4.19            1    10.12      7.8     0.027 /0.027         -
C-chatterbox-female-calm       26.1        166       202    4.45            6     4.91      4.5     0.027 /0.0           -
D-chatterbox-female-lively     25.4        170       210    3.88            5     3.05      3.3     0.027 /0.014         -
E-kokoro-american              28.6        151       198    3.34            8     3.42      6.1     0.027 /0.0           -

Full numbers are in status/voice-ab3.json on the ci-status branch. Caution: F0 variation is only a rough proxy for 'not monotone'. It can flag a flat voice, but a voice with large pitch movement can still sound unnatural, and a voice with less can still sound engaged through timing and loudness. Word error rate catches dropped or mispronounced words, not the quality of the delivery. Listening decides.
The MOS proxy (when present) is an automatic predictor trained on listener scores of read speech; treat it as a rough hint only.

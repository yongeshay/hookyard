"""Edit and Variants maths that needs no ffmpeg: timeline, captions, safe areas, alignment, gates, b-roll, music, bookkeeping."""
import pytest

from hookyard_engine.media import align, broll, captions as cap, gates, music, safe, timeline as tl, variantlog

SHOTS = [{"beat": "hook", "line": "Is your bottle warm again?", "shot": "to camera"},
         {"beat": "situation", "line": "You fill it at seven and by noon the ice is gone.", "shot": "desk"},
         {"beat": "point", "line": "The flask keeps drinks cold for a day.", "shot": "close shot of the flask"},
         {"beat": "point", "line": "The lid goes in the dishwasher.", "shot": "lid in a dishwasher rack"},
         {"beat": "cta", "line": "Open the link to see the details.", "shot": "link sticker"}]


def timed_words(shots, start=0.3, per=0.3, gap=0.5):
    """Script words 0.3 s each, a 0.5 s pause between beats."""
    out, t = [], start
    for s in shots:
        for w in s["line"].split():
            out.append(tl.Word(w, t, t + per))
            t += per
        t += gap
    return out


# ---------------------------------------------------------------- timeline maths
def test_trim_silences_shrinks_long_gaps_and_dead_air():
    kept = tl.trim_silences([(0.0, 0.8), (3.0, 4.0), (6.0, 6.2), (9.0, 10.0)], 10.0, max_gap=0.35, keep_gap=0.2, lead=0.08, tail=0.25)
    assert kept[0][0] == pytest.approx(0.72, abs=0.04)                  # leading dead air shrinks to about `lead`
    assert kept[-1][1] == pytest.approx(9.25, abs=0.04)                 # trailing dead air shrinks to about `tail`
    assert len(kept) == 2                                                # one long gap cut; the 0.2 s gap is kept whole
    gap = kept[1][0] - kept[0][1]
    assert gap == pytest.approx(0.8, abs=0.05)                           # a 1.0 s silence becomes 0.2 s: 0.8 s removed
    assert all(abs(a * tl.FPS - round(a * tl.FPS)) < 1e-6 for a, _ in kept)   # cuts sit on the frame grid


def test_trim_silences_without_silence_keeps_everything():
    assert tl.trim_silences([], 5.0) == [(0.0, 5.0)]


def test_time_maps_round_trip_and_clamp():
    kept = [(0.5, 2.0), (3.0, 4.0)]
    assert tl.out_duration(kept) == pytest.approx(2.5)
    assert tl.to_out(0.2, kept) == 0.0                   # before the first kept interval
    assert tl.to_out(1.0, kept) == pytest.approx(0.5)
    assert tl.to_out(2.5, kept) == pytest.approx(1.5)    # inside a removed region: the seam
    assert tl.to_out(3.5, kept) == pytest.approx(2.0)
    assert tl.to_src(2.0, kept) == pytest.approx(3.5)
    assert tl.to_src(0.5, kept) == pytest.approx(1.0)


def test_beats_and_cuts_fall_in_the_pauses():
    words = timed_words(SHOTS)
    beats = tl.assign_beats(SHOTS, words)
    assert [b.kind for b in beats] == ["hook", "situation", "point", "point", "cta"]
    assert beats[0].start == pytest.approx(0.3) and beats[0].end == pytest.approx(0.3 + 5 * 0.3)
    kept = [(0.0, words[-1].end + 0.3)]
    cuts = tl.beat_cuts_out(beats, kept, kept[0][1])
    assert cuts[0] == 0.0 and cuts[-1] == kept[0][1] and len(cuts) == 6
    for b, c in zip(beats[:-1], cuts[1:-1]):           # each cut is in the pause after its beat, on the frame grid
        assert b.end <= c <= b.end + 0.5
        assert abs(c * tl.FPS - round(c * tl.FPS)) < 1e-6
    assert cuts == sorted(cuts)


def test_assign_beats_needs_enough_words():
    with pytest.raises(ValueError):
        tl.assign_beats(SHOTS, timed_words(SHOTS)[:5])


def test_pieces_cover_the_range_split_at_seams_and_beats():
    kept = [(0.0, 2.0), (3.0, 5.0)]
    cuts = [0.0, 1.5, 3.0, 4.0]
    pieces = tl.make_pieces(kept, cuts)
    assert sum(p.dur for p in pieces) == pytest.approx(4.0)
    assert [p.beat for p in pieces] == [0, 1, 1, 2]       # the seam at 2.0 splits beat 1; beat boundaries split too
    assert pieces[0].src_a == 0.0 and pieces[2].src_a == pytest.approx(3.0)
    assert len({p.zoom for p in pieces}) >= 3
    hook = tl.make_pieces(kept, cuts, 0.0, 1.5)
    body = tl.make_pieces(kept, cuts, 1.5, 4.0)
    assert sum(p.dur for p in hook) == pytest.approx(1.5) and sum(p.dur for p in body) == pytest.approx(2.5)
    assert hook[-1].src_b == body[0].src_a                # the two segments meet exactly: no frame lost or repeated


# ---------------------------------------------------------------- alignment and word error rate
def test_wer():
    assert align.wer("a b c d".split(), "a b c d".split()) == 0
    assert align.wer("a b c d".split(), "a x c".split()) == pytest.approx(0.5)     # one substitution, one deletion
    assert align.wer([], []) == 0 and align.wer([], ["a"]) == 1


def test_norm_tokens_spells_numbers_and_drops_punctuation():
    assert align.norm_tokens("Cold for 24 hours, twenty-four!") == ["cold", "for", "twenty", "four", "hours", "twenty", "four"]


def test_align_uses_script_spelling_and_heard_times():
    heard = [tl.Word("Is", 0.0, 0.2), tl.Word("your", 0.2, 0.4), tl.Word("warmed", 0.4, 0.9), tl.Word("again", 1.0, 1.4)]
    words = align.align_to_script("Is your bottle warm again?".split(), heard)
    assert [w.text for w in words] == ["Is", "your", "bottle", "warm", "again?"]    # the script's spelling, not the recogniser's
    assert words[0].start == 0.0 and words[4].start == 1.0
    assert words[2].start < words[3].start < words[4].start                          # the unheard word got an interpolated time
    assert all(w.end > w.start for w in words)


def test_align_rejects_audio_that_is_not_the_script():
    with pytest.raises(ValueError):
        align.align_to_script(["alpha", "beta"], [tl.Word("zulu", 0, 1)])


def test_coverage_counts_near_spellings_inside_the_time_window():
    shown = [tl.Word("lunchtime", 1.0, 1.5), tl.Word("again", 1.6, 2.0), tl.Word("flask", 5.0, 5.4)]
    heard = [tl.Word("lunchime", 1.05, 1.5), tl.Word("again", 1.65, 2.0), tl.Word("flask", 2.0, 2.4)]   # last one is the wrong moment
    share, hit, n = align.coverage(heard, shown)
    assert (hit, n) == (2, 3) and share == pytest.approx(2 / 3)


# ---------------------------------------------------------------- captions and safe areas
def words_at(text, per=0.3, start=0.0):
    return [cap.CapWord(w, start + i * per, start + (i + 1) * per) for i, w in enumerate(text.split())]


def test_groups_are_short_phrases_that_end_at_punctuation():
    ws = words_at("You fill it at seven, pack your bag, and by noon the ice is gone.")
    groups = cap.group_words(ws)
    assert all(1 <= len(g) <= 4 for g in groups)
    assert [w for g in groups for w in g] == ws                       # nothing lost, order kept
    texts = [" ".join(w.text for w in g) for g in groups]
    assert any(t.endswith(",") for t in texts[:-1]) and texts[-1].endswith("gone.")      # commas and the full stop end groups
    assert sum(1 for g in groups if len(g) == 1) <= 1                  # no run of lone words


def test_group_never_exceeds_the_width_limit():
    ws = words_at("Extraordinarily unquestionably straightforward characteristics everywhere")
    for g in cap.group_words(ws, cap.rough_measure):
        lines = cap.layout(g, cap.rough_measure)
        assert lines is None or all(cap._width(line, cap.rough_measure) <= safe.CAPTION_MAX_W for line in lines)


def test_layout_prefers_one_line_then_two_balanced_lines():
    one = cap.layout(words_at("Is your bottle"), cap.rough_measure)
    assert len(one) == 1
    two = cap.layout(words_at("keeps drinks cold for"), lambda t, s: len(t) * 40.0)
    assert len(two) == 2 and sum(len(x) for x in two) == 4


def test_dialogues_follow_the_words_and_highlight_one_at_a_time():
    ws = words_at("Is your bottle warm again?")
    ds = cap.caption_dialogues(ws, cap.rough_measure, seg_end=1.6)
    assert all(d.kind == "caption" for d in ds)
    assert ds == sorted(ds, key=lambda d: d.start)
    assert all(b.start >= a.end - 1e-9 for a, b in zip(ds, ds[1:]))                      # never two at once
    assert all(d.text.count("\\c&H0000D7FF&") == 1 for d in ds)                         # exactly one emphasised word
    assert ds[0].start <= ws[0].start + 1e-9 and ds[-1].end <= 1.6 + 1e-9


def test_dialogues_for_a_later_segment_start_at_zero():
    ws = words_at("one two three four five six", per=0.5)
    ds = cap.caption_dialogues(ws, cap.rough_measure, seg_start=1.5, seg_end=3.0)
    assert ds and ds[0].start == 0.0 and ds[-1].end <= 1.5 + 1e-9
    assert "one" not in " ".join(d.text for d in ds)                                    # words before the segment are dropped


def test_captions_and_label_sit_inside_the_safe_area_and_apart():
    ws = words_at("The lid goes straight in the dishwasher, and it fits standard cup holders.")
    ds = cap.caption_dialogues(ws, cap.rough_measure)
    ds.append(cap.label_dialogue(5.0, "top-left", cap.rough_measure))
    assert cap.all_inside_safe(ds) and cap.captions_clear_of_label(ds)
    top, bottom = safe.H * safe.SAFE_TOP, safe.H * (1 - safe.SAFE_BOTTOM)
    for d in ds:
        assert d.box.y0 >= top and d.box.y1 <= bottom


def test_safe_box_is_the_platform_zones():
    x0, y0, x1, y1 = safe.SAFE_BOX
    assert y0 == round(1920 * 0.12) == 230 and y1 == round(1920 * 0.80) == 1536
    assert safe.Box(100, 300, 900, 1400).inside() and not safe.Box(100, 100, 900, 1400).inside()
    assert not safe.Box(100, 300, 900, 1600).inside()
    assert safe.Box(0, 0, 10, 10).overlaps(safe.Box(5, 5, 20, 20)) and not safe.Box(0, 0, 10, 10).overlaps(safe.Box(10, 0, 20, 10))


@pytest.mark.parametrize("platform", ["tiktok", "reels", "shorts", None, "unknown"])
def test_every_label_position_is_inside_the_safe_area(platform):
    for pos in safe.LABEL_ANCHORS:
        d = cap.label_dialogue(3.0, safe.label_position(platform, pos), cap.rough_measure)
        assert d.box.inside(), (platform, pos, d.box)


def test_ai_label_cannot_be_switched_off_for_an_ai_presenter():
    assert safe.resolve_ai_label(False, "stub") is True
    assert safe.resolve_ai_label(False, "modal") is True
    assert safe.resolve_ai_label(None, "stub") is True
    assert safe.resolve_ai_label(False, "upload") is False          # real footage may drop it, if the brand says so
    assert safe.resolve_ai_label(None, "upload") is True            # but the default stays on


def test_ass_file_has_styles_and_events():
    ds = cap.caption_dialogues(words_at("Is your bottle warm"), cap.rough_measure) + [cap.label_dialogue(2.0, "top-left", cap.rough_measure)]
    text = cap.build_ass(ds)
    assert "PlayResX: 1080" in text and "PlayResY: 1920" in text
    assert text.count("Dialogue:") == len(ds) and "AI-generated presenter" in text


# ---------------------------------------------------------------- quality gates
def good():
    return {"probe": {"ok": True, "duration_s": 25.0, "width": 1080, "height": 1920, "fps": 30.0, "fps_constant": True, "has_audio": True,
                      "size_bytes": 2_400_000},
            "decodes": {"ok": True, "error": ""}, "audio": {"peak_db": -1.3, "clipped": 0, "mean_db": -17.0, "lufs": -16.2},
            "captions": {"coverage": 0.97, "in_safe": True, "bbox": [182, 1110, 896, 1260]},
            "label": {"required": True, "present": True, "clear_of_captions": True}}


def test_gates_pass_a_good_video():
    r = gates.evaluate(good())
    assert r["ok"] and r["failed"] == [] and len(r["gates"]) == 11      # 11th: captions clear of product pictures


@pytest.mark.parametrize("change,gate", [
    (lambda m: m["probe"].update(duration_s=19.0), "duration"),
    (lambda m: m["probe"].update(duration_s=32.5), "duration"),
    (lambda m: m["probe"].update(width=720, height=1280), "resolution_fps"),
    (lambda m: m["probe"].update(fps=29.97), "resolution_fps"),
    (lambda m: m["probe"].update(fps_constant=False), "resolution_fps"),
    (lambda m: m["probe"].update(has_audio=False), "audio_present"),
    (lambda m: m["audio"].update(mean_db=-60.0), "audio_present"),
    (lambda m: m["audio"].update(peak_db=-0.2), "audio_not_clipping"),
    (lambda m: m["audio"].update(clipped=12), "audio_not_clipping"),
    (lambda m: m["audio"].update(lufs=-25.0), "loudness"),
    (lambda m: m["captions"].update(coverage=0.85), "captions_coverage"),
    (lambda m: m["captions"].update(coverage=None), "captions_coverage"),
    (lambda m: m["captions"].update(in_safe=False), "captions_in_safe_area"),
    (lambda m: m["label"].update(present=False), "ai_label"),
    (lambda m: m["label"].update(clear_of_captions=False), "ai_label"),
    (lambda m: m["decodes"].update(ok=False, error="moov atom not found"), "file_ok"),
    (lambda m: m["probe"].update(ok=False, error="file missing"), "file_ok"),
    (lambda m: m["probe"].update(size_bytes=90_000_000), "file_size"),
])
def test_each_gate_rejects_its_failure(change, gate):
    m = good()
    change(m)
    r = gates.evaluate(m)
    assert not r["ok"] and gate in r["failed"]


def test_label_not_required_passes_without_label():
    m = good()
    m["label"] = {"required": False, "present": False}
    assert gates.evaluate(m)["ok"]


def test_retry_adjustments_follow_the_failure():
    m = good()
    m["probe"]["duration_s"] = 35.0
    m["audio"]["peak_db"] = -0.1
    m["captions"]["in_safe"] = False
    m["captions"]["coverage"] = 0.5
    adj = gates.retry_adjustments(gates.evaluate(m))
    assert adj["max_gap"] < 0.35 and adj["headroom_db"] > 0 and adj["caption_width"] < 1 and adj["asr_retry"]
    assert gates.retry_adjustments(gates.evaluate(good())) == {}


# ---------------------------------------------------------------- b-roll and music
def obeats():
    words = timed_words(SHOTS)
    beats = tl.assign_beats(SHOTS, words)
    cuts = tl.beat_cuts_out(beats, [(0.0, 30.0)], 30.0)
    return tl.out_beats(beats, cuts)


ITEMS = broll.load_items([{"path": "flask.png", "tags": ["flask"]}, {"path": "lid.png", "tags": ["lid", "dishwasher"]}, {"path": "clip.mp4"}])


def test_broll_only_on_point_beats_alternating_cutaway_and_pip():
    pl = broll.plan_broll(obeats(), ITEMS)
    assert [p.mode for p in pl] == ["cutaway", "pip"]
    ob = [b for b in obeats() if b.kind == "point"]
    for p, b in zip(pl, ob):
        assert b.start <= p.start and p.end <= b.end
        assert broll.MIN_CUTAWAY <= p.end - p.start <= broll.MAX_CUTAWAY


def test_broll_matches_shot_notes_to_media_tags():
    pl = broll.plan_broll(obeats(), ITEMS)
    assert ITEMS[pl[0].item].path == "flask.png" and ITEMS[pl[1].item].path == "lid.png"


def test_no_media_means_no_broll():
    assert broll.plan_broll(obeats(), []) == []
    assert broll.load_items(None) == [] and broll.load_items([{"kind": "image"}]) == []


def test_media_kind_is_guessed_from_the_extension():
    assert ITEMS[2].kind == "video" and ITEMS[0].kind == "image"


def test_music_is_off_by_default_and_needs_confirmed_rights():
    assert music.choose(None) == (None, {"music": "off"})
    assert music.choose({"enabled": False, "tracks": [{"id": "a", "path": "a.mp3", "rights_confirmed": True}]})[0] is None
    t, note = music.choose({"enabled": True, "tracks": [{"id": "a", "path": "a.mp3"}, {"id": "b", "path": "b.mp3", "rights_confirmed": False}]})
    assert t is None and note["reason"] == "no usable tracks" and len(note["skipped"]) == 2


def test_music_picks_a_confirmed_track_deterministically():
    cfg = {"enabled": True, "volume_db": -20, "tracks": [{"id": "a", "path": "a.mp3", "rights_confirmed": True, "mood": "calm"},
                                                           {"id": "b", "path": "b.mp3", "rights_confirmed": True, "mood": "upbeat"},
                                                           {"id": "c", "path": "c.mp3"}]}
    picks = {music.choose(cfg, seed=s)[0].id for s in range(6)}
    assert picks == {"a", "b"}                                         # c has no confirmed rights, never picked
    assert music.choose(cfg, seed=3) == music.choose(cfg, seed=3)
    assert music.choose(cfg, seed=0, mood="upbeat")[0].id == "b"
    assert music.choose(cfg, seed=0)[1]["volume_db"] == -20


# ---------------------------------------------------------------- variant bookkeeping
def test_letters_a_to_t():
    assert variantlog.LETTERS == "ABCDEFGHIJKLMNOPQRST" and variantlog.MAX_VARIANTS == 20
    assert variantlog.label("C") == "Hook C"


def test_plan_assigns_letters_in_order():
    todo, dropped = variantlog.plan([11, 12, 13], [])
    assert [(p.hook_id, p.letter, p.redo) for p in todo] == [(11, "A", False), (12, "B", False), (13, "C", False)] and dropped == []


def test_plan_skips_done_retries_failed_with_the_same_letter():
    existing = [{"hook_id": 11, "letter": "A", "state": "done"}, {"hook_id": 12, "letter": "B", "state": "failed"}]
    todo, _ = variantlog.plan([11, 12, 13], existing)
    assert [(p.hook_id, p.letter, p.redo) for p in todo] == [(12, "B", True), (13, "C", False)]


def test_plan_never_hands_out_a_letter_twice_and_drops_the_21st_hook():
    todo, dropped = variantlog.plan(list(range(1, 23)), [])
    assert [p.letter for p in todo] == list(variantlog.LETTERS) and dropped == [21, 22]
    todo2, dropped2 = variantlog.plan(list(range(1, 23)), [{"hook_id": i, "letter": variantlog.LETTERS[i - 1], "state": "done"} for i in range(1, 21)])
    assert todo2 == [] and dropped2 == [21, 22]


def test_summary_counts():
    s = variantlog.summary([{"hook_id": 1, "letter": "A", "state": "done"}, {"hook_id": 2, "letter": "B", "state": "failed"}])
    assert s == {"done": 1, "failed": 1, "letters_done": ["A"], "letters_failed": ["B"]}

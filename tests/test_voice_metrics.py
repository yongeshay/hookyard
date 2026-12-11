"""Pure parts of the objective voice checks (numpy only; the pitch tracker and whisper.cpp are not needed here)."""
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
import voice_metrics as vm  # noqa: E402

RATE = 22050


def _speech(seconds, hz=200.0):
    t = np.arange(int(seconds * RATE)) / RATE
    return 0.2 * np.sin(2 * np.pi * hz * t) * (1 + 0.3 * np.sin(2 * np.pi * 3 * t))


def test_pauses_are_found_with_their_lengths_and_the_edges_are_reported_apart():
    x = np.concatenate([np.zeros(int(0.5 * RATE)), _speech(1.0), np.zeros(int(0.6 * RATE)), _speech(1.0),
                        np.zeros(int(0.2 * RATE)), _speech(1.0), np.zeros(int(0.4 * RATE))])
    db = vm.frame_db(x, RATE)
    inner, lead, trail, thr = vm.pauses_from(db)
    assert [round(l, 1) for _, l in inner] == [0.6, 0.2]
    assert round(lead, 1) == 0.5 and round(trail, 1) == 0.4
    spans = vm.phrase_spans(db, thr)
    assert len(spans) == 3


def test_energy_spread_is_larger_for_a_read_with_louder_and_softer_phrases():
    flat = np.concatenate([_speech(1.0), np.zeros(int(0.3 * RATE)), _speech(1.0)])
    varied = np.concatenate([_speech(1.0), np.zeros(int(0.3 * RATE)), 0.2 * _speech(1.0)])
    e_flat = vm.energy_stats(vm.frame_db(flat, RATE), -60)["sd_db"]
    e_varied = vm.energy_stats(vm.frame_db(varied, RATE), -60)["sd_db"]
    assert e_varied > e_flat + 2


def test_the_caveat_about_pitch_is_part_of_the_report_text():
    assert "rough proxy" in vm.CAVEAT


def test_join_jumps_are_larger_for_a_read_whose_sentences_differ_in_pitch_and_level():
    pytest.importorskip("parselmouth")
    gap = np.zeros(int(0.5 * RATE))
    steady = np.concatenate([_speech(1.0, 200), gap, _speech(1.0, 200), gap, _speech(1.0, 200)])
    jumpy = np.concatenate([_speech(1.0, 200), gap, 0.25 * _speech(1.0, 300), gap, _speech(1.0, 150)])
    out = []
    for x in (steady, jumpy):
        db = vm.frame_db(x, RATE)
        inner, _, _, thr = vm.pauses_from(db)
        out.append(vm.join_stats(x, db, inner, thr))
    assert out[0]["count"] == out[1]["count"] == 2
    assert out[0]["pitch_jump_st_max"] < 0.5 < 3 < out[1]["pitch_jump_st_max"]
    assert out[0]["loudness_jump_db_max"] < 2.0 < 6 < out[1]["loudness_jump_db_max"]
    assert vm.join_stats(steady, db, [], thr) == {"count": 0}

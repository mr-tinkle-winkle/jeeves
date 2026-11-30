"""Recent wake-ups: kept as clips, marked good or bad, and learned from."""
import time


def _wait(pred, t=5):
    end = time.time() + t
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


class STT:
    def __init__(self, text):
        self.text = text

    def transcribe(self, pcm, prompt="", language="en"):
        return self.text


def _wake(engine, monkeypatch, heard):
    monkeypatch.setattr(engine.models, "stt", lambda agent=None: STT(heard))
    engine._wake_words["microphone"] = [("jeeves", 1.0, 0.12)]
    engine._start_listen("microphone", "jeeves", "jeeves", [], None, 0, name_audio=[b"\1\0" * 480], conf=1.0)
    s = engine.sessions["microphone"]
    s.feed(b"\1\0" * 4800, True, time.time())
    s.got_speech, s.voiced_frames = True, 50
    engine.end_session(s)
    return s


def test_a_wake_up_is_kept_with_what_happened(engine, monkeypatch):
    s = _wake(engine, monkeypatch, "Guh.")
    assert _wait(lambda: engine.clips.list() and engine.clips.list()[0]["outcome"].startswith("ignored"))
    c = engine.clips.list()[0]
    assert c["heard"] == "Guh." and c["agent"] == "jeeves" and c["words"] == [["jeeves", 1.0, 0.12]]
    assert _wait(lambda: engine.clips.list()[0]["path"])
    assert s.clip_id == c["id"]


def test_marking_teaches_decoys_recordings_and_length(engine, monkeypatch):
    for _ in range(3):
        _wake(engine, monkeypatch, "Guh.")
    assert _wait(lambda: len(engine.clips.list()) == 3 and all(c["path"] for c in engine.clips.list()), t=15)
    for c in engine.clips.list():
        res = engine.clips.mark(c["id"], False, "guh")
    assert engine.settings.get("wake_word.extra_decoys") == ["guh"]
    for _ in range(3):
        monkeypatch.setattr(engine, "handle_text", lambda *a, **k: {})
        engine._wake_words["microphone"] = [("jeeves", 1.0, 0.42)]
        engine._start_listen("microphone", "jeeves", "jeeves", [], None, 0, name_audio=[b"\1\0" * 480], conf=1.0)
        s = engine.sessions["microphone"]
        s.feed(b"\1\0" * 4800, True, time.time())
        s.got_speech, s.voiced_frames = True, 50
        monkeypatch.setattr(engine.models, "stt", lambda agent=None: STT("Jeeves, what time is it"))
        engine.end_session(s)
    # each clip's audio is written, and speech recognition has filled in what it heard (a good clip with
    # nothing heard yet has no text to become a recording: on a busy build machine that came second)
    assert _wait(lambda: len(engine.clips.list()) == 6 and all(
        c["path"] and (c["verdict"] or c["heard"]) for c in engine.clips.list()), t=15)
    for c in [c for c in engine.clips.list() if not c["verdict"]]:
        res = engine.clips.mark(c["id"], True)
    assert res["recording"] == "Jeeves, what time is it"
    cuts = engine.settings.get("wake_word.learned_min_seconds_by_word")
    assert set(cuts) == {"jeeves"} and 0.12 < cuts["jeeves"] < 0.42
    assert len(engine.training.recordings()) == 6         # the "guh"s too, with what they really were


def test_only_the_last_ones_are_kept(engine, monkeypatch):
    engine.settings.set("wake_word.clips_kept", 2)
    for _ in range(3):
        engine.clips.add(b"\0\0" * 1600, "jeeves", "microphone")
    assert len(engine.clips.list()) == 2


def test_a_learned_name_length_is_per_word_and_leaves_room_for_quicker_voices(engine):
    from jeeves.models.backends import WakeRecognizer
    for n in range(4):
        cid = engine.clips.add(b"\0\0" * 1600, "jeeves", "microphone", "jeeves", 1.0, words=[["jeeves", 1.0, 0.60]])
        engine.clips.update(cid, verdict="good")
        cid = engine.clips.add(b"\0\0" * 1600, "jeeves", "microphone", "jeeves", 1.0, words=[["jeeves", 1.0, 0.10]])
        engine.clips.update(cid, verdict="bad", said="guh")
    engine.settings.set("wake_word.learned_min_seconds", 0.51)     # the old one-for-everything number
    cut = engine.clips.relearn_length()["min_seconds"]["jeeves"]
    assert cut == 0.35 and engine.settings.get("wake_word.learned_min_seconds") == 0
    WakeRecognizer.MIN_SECONDS = {"jeeves": cut}
    try:
        assert WakeRecognizer.long_enough("jeeves", 0.42) == 1.0    # a quicker "Jeeves" (it was 0.2 at 0.51)
        assert WakeRecognizer.long_enough("jeeves", 0.12) == 0.2    # a "guh"
        assert WakeRecognizer.long_enough("brian", 0.30) == 1.0     # other names aren't touched
    finally:
        WakeRecognizer.MIN_SECONDS = {}
    assert _wait(lambda: all(c["path"] for c in engine.clips.list()))    # (the audio is written before teardown)

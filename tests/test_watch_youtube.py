"""Screen watching and YouTube, without a screen or the internet."""
import pytest


def test_watch_reply_parsing():
    from jeeves.daemon.watcher import parse
    assert parse("SEEN: a boss fight\nSAY: Watch the left!") == ("a boss fight", "Watch the left!")
    assert parse("SEEN: inventory screen\nSAY: PASS") == ("inventory screen", "")
    assert parse("SEEN: menu\nSAY: (pass)")[1] == ""


def test_change_detection_sees_small_text_changes():
    from jeeves.daemon.watcher import CHANGED, difference
    a = bytes([200] * 20736)
    b = bytearray(a)
    for i in range(20):                          # ~two digits changing on a big screen
        b[5000 + i] = 40
    assert difference(a, a) == 0 and difference(a, bytes(b)) > CHANGED
    assert difference(None, a) == 1.0


@pytest.mark.parametrize("text,args", [
    ("Jeeves, watch my screen", {"action": "start", "focus": ""}),
    ("Jeeves, watch my screen and tell me when the render finishes", {"action": "start",
                                                                      "focus": "when the render finishes"}),
    ("Jeeves, commentate my game", {"action": "start"}),
    ("Jeeves, stop watching", {"action": "stop"}),
])
def test_watch_routing(engine, text, args):
    d = engine.intent.decide(dict(engine.agents()["jeeves"], id="jeeves"), text)
    assert d.function == "watch_screen" and all(d.args.get(k) == v for k, v in args.items())


@pytest.mark.parametrize("text,args", [
    ("Jeeves, pull up the newest video from moist critikal", {"channel": "moist critikal", "newest": True}),
    ("Jeeves, play lofi hip hop on youtube", {"query": "lofi hip hop"}),
    ("Jeeves, pause the video", {"action": "pause"}),
    ("Jeeves, close the video", {"action": "stop"}),
])
def test_youtube_routing(engine, text, args):
    d = engine.intent.decide(dict(engine.agents()["jeeves"], id="jeeves"), text)
    assert d.function == "youtube" and all(d.args.get(k) == v for k, v in args.items())


def test_skip_only_routes_to_the_video_while_one_plays(engine):
    agent = dict(engine.agents()["jeeves"], id="jeeves")
    assert engine.intent.decide(agent, "Jeeves, skip ahead 30 seconds").function != "youtube"
    engine.video_state["playing"] = True
    d = engine.intent.decide(agent, "Jeeves, skip ahead 30 seconds")
    assert d.function == "youtube" and d.args == {"action": "forward", "seconds": 30.0}


def fake_ytdlp(monkeypatch):
    from jeeves.functions.partials import youtube as yt
    calls = []

    def run(*args, timeout=60):
        calls.append(args)
        target = args[-1]
        if target.startswith("ytsearch"):
            return {"entries": [
                {"id": "a1", "title": "Moist Meter: Some Movie", "channel": "penguinz0", "channel_id": "UCq6V"},
                {"id": "b2", "title": "Reacting to Moist Critikal", "channel": "Random Fan", "channel_id": "UCfan"},
                {"id": "c3", "title": "Moist Critikal Podcast", "channel": "Moist Critikal", "channel_id": "UCmc"}]}
        if "/channel/UCmc/videos" in target:
            return {"channel": "Moist Critikal", "entries": [
                {"id": "new1", "title": "This Game Is Broken"}, {"id": "old2", "title": "Elden Ring DLC Is Hard"}]}
        if target.startswith("https://www.youtube.com/watch"):
            return {"title": "This Game Is Broken", "channel": "Moist Critikal", "webpage_url": target,
                    "requested_formats": [{"url": "https://v.example/1080.mp4", "vcodec": "avc1", "acodec": "none"},
                                          {"url": "https://a.example/a.m4a", "vcodec": "none", "acodec": "mp4a"}]}
        raise AssertionError(target)
    monkeypatch.setattr(yt, "_ytdlp", run)
    return calls


def test_newest_video_from_a_channel(monkeypatch):
    from jeeves.functions.partials import youtube as yt
    fake_ytdlp(monkeypatch)
    assert yt.find_channel("moist critikal") == ("UCmc", "Moist Critikal")
    assert yt.pick(channel="moist critikal", newest=True)["id"] == "new1"
    assert yt.pick(query="elden ring", channel="moist critikal")["id"] == "old2"    # topic within the channel
    s = yt.streams("https://www.youtube.com/watch?v=new1")
    from jeeves.daemon import streamproxy                    # the player opens them through the local proxy
    real = {k: v["url"] for k, v in streamproxy._streams.items()}
    assert real[s["video"].rsplit("/", 1)[1]].endswith("1080.mp4") and real[s["audio"].rsplit("/", 1)[1]].endswith("a.m4a")


def test_youtube_function_opens_the_player(engine, monkeypatch):
    fake_ytdlp(monkeypatch)
    events, said = [], []
    engine.publish = lambda t, d: events.append((t, d))
    engine.speak = lambda ctx, t: said.append(t)
    engine.handle_text("Jeeves, pull up the newest video from moist critikal", "jeeves", wait=True)
    video = next(d for t, d in events if t == "video")
    assert video["action"] == "play" and video["title"] == "This Game Is Broken" and video["audio"]
    assert said == ["Here's This Game Is Broken from Moist Critikal."] and engine.video_state["playing"]


def fake_youtube(monkeypatch, handles=None, channel_results=None, video_results=None, uploads=None, inside=None):
    from jeeves.functions.partials import youtube as yt
    calls = []

    def run(*args, timeout=60):
        calls.append(args[-1])
        t = args[-1]
        if "/@" in t:
            h = t.split("/@")[1].split("/")[0]
            if h in (handles or {}):
                return handles[h]
            raise yt.FunctionError("no such handle")
        if "sp=EgIQAg" in t:
            return {"entries": channel_results or []}
        if t.startswith("ytsearch"):
            return {"entries": video_results or []}
        if "/search?query=" in t:
            cid = t.split("/channel/")[1].split("/")[0]
            return {"entries": (inside or {}).get(cid, [])}
        if t.endswith("/videos"):
            cid = t.split("/channel/")[1].split("/")[0]
            return {"entries": (uploads or {}).get(cid, [])}
        raise AssertionError(t)
    monkeypatch.setattr(yt, "_ytdlp", run)
    return calls


def test_newest_video_uses_the_exact_channel_not_the_top_search_hit(monkeypatch):
    from jeeves.functions.partials import youtube as yt
    fake_youtube(monkeypatch,
                 handles={"alexbale": {"channel": "Alex Bale", "channel_id": "UCab", "entries": [{"id": "x"}]}},
                 video_results=[{"id": "r1", "title": "Alex Bale reacts", "channel": "Fan Channel", "channel_id": "UCfan"}],
                 uploads={"UCab": [{"id": "newest", "title": "Brand new video"}, {"id": "old", "title": "Old one"}]})
    assert yt.find_channel("alex bale") == ("UCab", "Alex Bale")
    assert yt.pick(channel="alex bale", newest=True)["id"] == "newest"


def test_described_video_is_found_inside_the_named_channel(monkeypatch):
    from jeeves.functions.partials import youtube as yt
    fake_youtube(monkeypatch,
                 handles={"alexbale": {"channel": "Alex Bale", "channel_id": "UCab", "entries": []}},
                 video_results=[{"id": "pixar", "title": "The Pixar Theory Explained", "channel": "Random Guy",
                                 "channel_id": "UCr"}],
                 uploads={"UCab": [{"id": "n1", "title": "Something else"}]},
                 inside={"UCab": [{"id": "sb", "title": "I Combined Every SpongeBob Conspiracy Theory Into One"},
                                  {"id": "x", "title": "Ranking Cartoon Villains"}]})
    args = yt.parse_request("pull up the alex bale video that combines all the spongebob conspiracy theories into one")
    assert args["channel"] == "alex bale" and "spongebob" in args["query"]
    assert yt.pick(args["query"], args["channel"], args["newest"])["id"] == "sb"
    # even when the intent model passes it all as one query
    assert yt.pick("alex bale video that combines all the spongebob conspiracy theories into one")["id"] == "sb"


def test_search_ranks_by_how_well_the_title_fits(monkeypatch):
    from jeeves.functions.partials import youtube as yt
    fake_youtube(monkeypatch, video_results=[
        {"id": "a", "title": "Pixar Conspiracy Theories", "channel": "Some Guy", "channel_id": "UC1"},
        {"id": "b", "title": "Every SpongeBob Conspiracy Theory Combined", "channel": "Other", "channel_id": "UC2"}])
    assert yt.pick("spongebob conspiracy theories combined")["id"] == "b"


def test_streams_carry_qualities_chapters_and_fps(monkeypatch):
    from jeeves.functions.partials import youtube as yt
    monkeypatch.setattr(yt, "_ytdlp", lambda *a, timeout=60: {
        "title": "T", "channel": "C", "webpage_url": "https://www.youtube.com/watch?v=x",
        "formats": [{"height": 1080, "vcodec": "avc1"}, {"height": 720, "vcodec": "avc1"},
                    {"height": 360, "vcodec": "vp9"}, {"vcodec": "none", "acodec": "mp4a"}],
        "requested_formats": [{"url": "https://v/1080", "vcodec": "avc1", "height": 1080, "fps": 60},
                              {"url": "https://a/a", "vcodec": "none", "acodec": "mp4a"}],
        "chapters": [{"start_time": 0, "end_time": 60, "title": "Intro"},
                     {"start_time": 60, "end_time": 300, "title": "The theory"}]})
    s = yt.streams("https://www.youtube.com/watch?v=x")
    assert s["heights"] == [1080, 720, 360] and s["height"] == 1080 and s["fps"] == 60
    assert [c["title"] for c in s["chapters"]] == ["Intro", "The theory"]


@pytest.mark.parametrize("text,action", [("next chapter", "next_chapter"), ("go to the previous chapter",
                                                                          "previous_chapter"),
                                         ("speed it up", "faster"), ("slow down", "slower")])
def test_player_voice_controls_while_playing(engine, text, action):
    engine.video_state["playing"] = True
    d = engine.intent.decide(dict(engine.agents()["jeeves"], id="jeeves"), f"Jeeves, {text}")
    assert d.function == "youtube" and d.args == {"action": action}


def _multimedia_works() -> bool:
    """Whether Qt Multimedia can make an audio output here. With no audio server (a build sandbox),
    Qt 6.12 crashes the whole process doing it (QMediaDevices segfaults), so it's tried in a child."""
    import subprocess
    import sys
    probe = ("from PySide6.QtWidgets import QApplication; app = QApplication([]); "
             "from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer; "
             "p = QMediaPlayer(); o = QAudioOutput(); p.setAudioOutput(o)")
    try:
        return subprocess.run([sys.executable, "-c", probe], capture_output=True, timeout=60,
                              env=dict(__import__("os").environ, QT_QPA_PLATFORM="offscreen")).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def test_player_controls(monkeypatch):
    pytest.importorskip("PySide6.QtMultimedia")
    if not _multimedia_works():
        pytest.skip("Qt Multimedia can't make an audio output here (no audio server)")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])          # noqa: F841
    from jeeves.video_player import VideoPlayer
    calls = []
    p = VideoPlayer(lambda method, **kw: calls.append((method, kw)))
    p.play({"title": "T", "channel": "C", "video": "file:///dev/null", "audio": None, "page": "https://y/x",
            "fps": 50, "height": 1080, "heights": [1080, 720], "fullscreen": False,
            "chapters": [{"start": 0, "title": "Intro"}, {"start": 60, "title": "Part 2"}, {"start": 120, "title": "End"}]})
    p.change_speed(1)
    assert p.rate == 1.25 and p.speed_btn.text() == "1.25×"     # (no multimedia backend in a build sandbox:
    p.set_speed(9)                                               #  the player keeps its own speed)
    assert p.rate == 2.0
    assert p.chapter_at(75_000)["title"] == "Part 2" and p.chapter_at(5_000)["title"] == "Intro"
    p.set_quality(720)
    assert calls[-1][0] == "video.quality" and calls[-1][1]["height"] == 720
    p.controls_shown = True
    p.video.pause()
    p.hide_controls()
    p.close()
    assert calls[-1] == ("video.closed", {"position": 0})


def test_youtube_signs_in_with_a_browser_login_when_asked(monkeypatch, tmp_path):
    """YouTube's "sign in to confirm you're not a bot": try again with the YouTube login of a browser."""
    import json
    import os
    import stat
    from jeeves.functions.partials import youtube as yt
    log = tmp_path / "calls"
    fake = tmp_path / "yt-dlp"
    fake.write_text("#!/bin/sh\necho \"$@\" >> " + str(log) + "\n"
                    "case \"$*\" in *cookies-from-browser*) echo '" + json.dumps({"entries": []}) + "'; exit 0;; esac\n"
                    "echo \"ERROR: [youtube] abc: Sign in to confirm you're not a bot\" >&2; exit 1\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(yt, "which", lambda name: str(fake))
    monkeypatch.setattr(yt, "installed_browsers", lambda: ["firefox"])
    yt._working.clear()
    yt.configure("auto")
    assert yt.search("lofi") == []
    calls = log.read_text().splitlines()
    assert len(calls) == 2 and "--cookies-from-browser firefox" in calls[1]
    yt.search("lofi")                                     # the login that worked is used first from now on
    assert "--cookies-from-browser firefox" in log.read_text().splitlines()[2]
    yt.configure("off")
    import pytest
    from jeeves.functions.base import FunctionError
    with pytest.raises(FunctionError, match="signed-in"):
        yt.search("lofi")
    yt.configure("auto")
    yt._working.clear()
    assert os.path.exists(fake)


def test_the_channel_people_mean_beats_a_small_one_with_the_exact_name(monkeypatch):
    """"the newest moist critikal video": penguinz0, not an old channel that's literally called Moist Critikal."""
    from jeeves.functions.partials import youtube as yt
    fake_youtube(monkeypatch,
                 handles={"moistcritikal": {"channel": "Moist Critikal", "channel_id": "UCold",
                                            "channel_follower_count": 9000, "entries": [{"id": "x"}]}},
                 channel_results=[{"id": "UCpen", "channel_id": "UCpen", "channel": "penguinz0",
                                   "channel_follower_count": 16000000},
                                  {"id": "UCold", "channel_id": "UCold", "channel": "Moist Critikal",
                                   "channel_follower_count": 9000}],
                 video_results=[{"id": f"v{i}", "title": "Moist Meter", "channel": "penguinz0", "channel_id": "UCpen"}
                                for i in range(6)],
                 uploads={"UCpen": [{"id": "today", "title": "New video"}], "UCold": [{"id": "lastyear", "title": "x"}]})
    assert yt.find_channel("moist critikal")[0] == "UCpen"
    assert yt.pick(channel="moist critikal", newest=True)["id"] == "today"


def test_youtube_says_why_it_cant_look_rather_than_that_the_channel_doesnt_exist(monkeypatch):
    from jeeves.functions.base import FunctionError
    from jeeves.functions.partials import youtube as yt
    monkeypatch.setattr(yt, "which", lambda name: None)
    import pytest
    with pytest.raises(FunctionError, match="yt-dlp isn't installed"):
        yt.find_channel("moist critikal")


def test_a_spoken_channel_name_with_a_space_finds_the_same_channel_as_one_word(monkeypatch):
    """'moist critikal' (as speech recognition writes it) found a clips channel; 'moistcritikal' the real one."""
    from jeeves.functions.partials import youtube as yt
    main = {"channel_id": "UCmain", "channel": "penguinz0", "channel_follower_count": 17_000_000}
    clips = {"channel_id": "UCclips", "channel": "Moist Critikal Clips", "channel_follower_count": 9_000}

    def fake_try(*args, errors=None, **kw):
        url = args[-1]
        if "/@" in url:
            return None
        q = yt.urllib.parse.unquote(url.split("search_query=")[1].split("&")[0])
        return {"entries": [main, clips] if q == "moistcritikal" else [clips, main]}

    def fake_search(q, errors=None):
        owners = [main] * 5 if q == "moistcritikal" else [clips, clips, clips, main, main]
        return [{"id": f"v{i}", "channel_id": o["channel_id"], "channel": o["channel"]} for i, o in enumerate(owners)]
    monkeypatch.setattr(yt, "_try", fake_try)
    monkeypatch.setattr(yt, "_try_search", fake_search)
    assert yt.find_channel("moistcritikal")[0] == "UCmain"
    assert yt.find_channel("moist critikal")[0] == "UCmain"


def test_a_huge_unrelated_channel_in_the_results_is_not_picked(monkeypatch):
    """'the newest moist critikal video' opened a CNN video: CNN's subscribers outweighed everything."""
    from jeeves.functions.partials import youtube as yt
    main = {"channel_id": "UCmain", "channel": "penguinz0", "channel_follower_count": 17_000_000}
    cnn = {"channel_id": "UCcnn", "channel": "CNN", "channel_follower_count": 18_000_000}
    clips = {"channel_id": "UCclips", "channel": "Moist Critikal Clips", "channel_follower_count": 9_000}

    def fake_try(*args, errors=None, **kw):
        if "/@" in args[-1]:
            return None
        return {"entries": [cnn, clips, main]}

    def fake_search(q, errors=None):          # a few CNN reports about him in the results
        owners = [main, main, main, cnn, cnn, clips] if q == "moistcritikal" else [clips, main, main, cnn, cnn]
        return [{"id": f"v{i}", "channel_id": o["channel_id"], "channel": o["channel"]} for i, o in enumerate(owners)]
    monkeypatch.setattr(yt, "_try", fake_try)
    monkeypatch.setattr(yt, "_try_search", fake_search)
    assert yt.find_channel("moist critikal")[0] == "UCmain"


def test_the_newest_video_skips_premieres_and_members_only(monkeypatch):
    from jeeves.functions.partials import youtube as yt
    entries = [{"id": "up", "title": "Tomorrow's video", "live_status": "is_upcoming"},
               {"id": "mem", "title": "Members early access", "availability": "subscriber_only", "duration": 600},
               {"id": "new", "title": "The real newest", "duration": 700},
               {"id": "old", "title": "Older", "duration": 800}]
    monkeypatch.setattr(yt, "_ytdlp", lambda *a, **k: {"entries": entries, "channel": "Moist Critikal"})
    assert [v["id"] for v in yt.channel_uploads("UCx")] == ["new", "old"]

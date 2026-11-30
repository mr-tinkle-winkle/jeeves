import asyncio
import threading
import time

from jeeves import ipc


def start_server():
    from jeeves.daemon.server import Server
    srv = Server(start_io=False)
    loop = asyncio.new_event_loop()
    stop = threading.Event()

    async def run():
        from jeeves import paths
        paths.ensure_all()
        server = await asyncio.start_unix_server(srv.handle, path=str(paths.socket_path()))
        srv.loop = asyncio.get_running_loop()
        async with server:
            while not stop.is_set():
                await asyncio.sleep(0.05)

    t = threading.Thread(target=lambda: loop.run_until_complete(run()), daemon=True)
    t.start()
    for _ in range(100):
        try:
            ipc.call("ping")
            break
        except ipc.DaemonUnavailable:
            time.sleep(0.05)
    return srv, stop


def test_requests_events_and_locks(system_settings):
    system_settings({"summary": {"minutes": 15}})
    srv, stop = start_server()
    try:
        assert ipc.call("ping") == "pong"
        got = []
        sub = ipc.Subscriber(["settings", "history"], lambda topic, data: got.append(topic)).start()
        time.sleep(0.3)
        ipc.call("settings.set", changes={"memory.recent_count": 5})
        assert ipc.call("settings.get", path="memory.recent_count")["value"] == 5
        res = ipc.call("settings.get")
        assert "summary.minutes" in res["locked"]
        try:
            ipc.call("settings.set", changes={"summary.minutes": 20})
            raise AssertionError("locked key changed")
        except ipc.DaemonError as exc:
            assert "NixOS" in str(exc)
        entry = ipc.call("request.dry_run", text="Jeeves, set a timer for 3 minutes")
        assert entry["function"] == "timers"
        ipc.call("request.text", text="Jeeves, set a timer for 3 minutes")
        for _ in range(100):
            if "history" in got:
                break
            time.sleep(0.05)
        assert "settings" in got and "history" in got
        try:
            ipc.call("no.such.method")
            raise AssertionError
        except ipc.DaemonError as exc:
            assert "unknown method" in str(exc)
        sub.stop()
    finally:
        stop.set()
        srv.engine.timers.stop()


def test_cli_reports_missing_daemon(capsys):
    from jeeves.cli import main
    assert main(["status"]) == 2
    assert "isn't running" in capsys.readouterr().err


def test_cli_toggle_stops_and_starts_the_daemon(capsys, monkeypatch):
    from jeeves import config, service
    from jeeves.cli import main
    srv, stop = start_server()
    srv.engine.on_exit = stop.set                  # what the real server wires up
    servers = [(srv, stop)]
    monkeypatch.setattr(service, "start", lambda timeout=20: servers.append(start_server()))
    try:
        assert main(["--toggle"]) == 0
        assert "off" in capsys.readouterr().out
        assert not service.running()                                   # the daemon stopped
        assert config.Settings().get("general.enabled") is False      # and stays off next login
        assert main(["on"]) == 0
        assert "on" in capsys.readouterr().out
        assert len(servers) == 2 and service.running() and ipc.call("power.get") is True
        servers[1][0].engine.on_exit = servers[1][1].set
        assert main(["off"]) == 0 and not service.running()
    finally:
        for s, st in servers:
            st.set()
            s.engine.timers.stop()


def test_daemon_does_not_start_while_switched_off():
    import asyncio as _asyncio
    from jeeves import config
    from jeeves.daemon.server import Server
    config.Settings().set("general.enabled", False)
    srv = Server(start_io=False)
    _asyncio.run(_asyncio.wait_for(srv.serve(), 10))                # returns instead of serving
    from jeeves import service
    assert not service.running()

def test_switching_off_and_straight_back_on_keeps_it_running(monkeypatch):
    from jeeves import service
    srv, stop = start_server()
    srv.engine.on_exit = stop.set
    started = []
    monkeypatch.setattr(service, "start", lambda timeout=20: started.append(1))
    try:
        ipc.call("power.set", on=False)
        service.power_on()                         # within the moment it takes to leave
        time.sleep(1.0)
        assert service.running() and ipc.call("power.get") is True and not started
        assert not stop.is_set()                   # (the exit it had planned didn't happen)
        ipc.call("power.set", on=False)
        time.sleep(1.0)
        assert stop.is_set()                       # left alone, off still stops it
    finally:
        stop.set()
        srv.engine.timers.stop()

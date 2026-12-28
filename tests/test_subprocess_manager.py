"""The three CLI routers share ONE subprocess run manager."""

from __future__ import annotations

import asyncio
import json

import pytest


@pytest.mark.parametrize("phase", ["before", "spawn", "published", "nonzero", "launch"])
def test_cancel_publication(monkeypatch, phase):
    from avior_dedup.server import subprocess_manager as sm

    manager = sm.SubprocessRunManager("test")
    loop = asyncio.new_event_loop()
    run = sm.SubprocessRun(run_id=7, state="running", loop=loop)
    manager.runs[7] = run
    manager.active_run_id = 7
    events, finished, messages = [], [], []

    class FakeProc:
        returncode = 1

        def kill(self):
            assert not manager.start_lock.locked()
            events.append("kill")
            self.returncode = -9

        @property
        def stdout(self):
            events.append("read")
            if phase == "published":
                manager.cancel(7)
                manager.cancel(7)
            return iter(())

        def wait(self):
            events.append("wait")

    def spawn(*args, **kwargs):
        events.append("spawn")
        if phase == "spawn":
            manager.cancel(7)
        if phase == "launch":
            raise OSError("no executable")
        return FakeProc()

    monkeypatch.setattr(sm.subprocess, "Popen", spawn)
    monkeypatch.setattr(sm.history, "finish_run", lambda *args: finished.append((manager.active_run_id, *args)))
    monkeypatch.setattr(manager, "broadcast", lambda _, msg: messages.append(msg))
    try:
        if phase == "before":
            manager.cancel(7)
        manager.execute(7, ["test"])
    finally:
        loop.close()
    assert events == {
        "before": [], "spawn": ["spawn", "kill", "read", "wait"],
        "published": ["spawn", "read", "kill", "wait"],
        "nonzero": ["spawn", "read", "wait"], "launch": ["spawn"],
    }[phase]
    error = {"nonzero": "exit code 1", "launch": "no executable"}.get(phase)
    state = "failed" if error else "cancelled"
    assert finished == [(7, 7, state, {"error": error} if error else {})]
    assert messages == [{"type": "status", "state": state, "error": error}]
    assert manager.active_run_id is run.process is None


@pytest.mark.parametrize("case", ["live", "history", "deleted"])
def test_status_changes_during_accept(monkeypatch, case):
    from avior_dedup.server import subprocess_manager as sm

    async def stream():
        manager = sm.SubprocessRunManager("test")
        run = sm.SubprocessRun(run_id=7, state="running", loop=asyncio.get_running_loop())
        if case == "live":
            manager.runs[7] = run
        messages = []

        def get_run(run_id):
            if case == "deleted" and run.state == "completed":
                return None
            return {"status": run.state, "module": "test"}

        class Socket:
            async def accept(self):
                run.state = "completed"

            async def send_text(self, text):
                messages.append(json.loads(text))

            async def close(self, code=1000):
                self.code = code

        monkeypatch.setattr(sm.history, "get_run", get_run)
        monkeypatch.setattr(sm.history, "list_run_log", lambda _: ["A"])
        socket = Socket()
        await sm.stream_run_websocket(socket, manager, 7)
        if case == "deleted":
            assert socket.code == 4004 and not messages
        else:
            assert messages == [{"type": "log", "line": "A"},
                                {"type": "status", "state": "completed", "error": None}]

    asyncio.run(stream())

def test_all_routers_use_the_shared_manager():
    from avior_dedup.server import (
        addrating_routes,
        movetranscoded_routes,
        scraper_routes,
    )
    from avior_dedup.server.subprocess_manager import SubprocessRunManager

    expected = {
        scraper_routes: "scraper",
        addrating_routes: "add_rating",
        movetranscoded_routes: "move_transcoded",
    }
    for module, name in expected.items():
        manager = module._manager
        assert isinstance(manager, SubprocessRunManager), module.__name__
        assert manager.module == name, module.__name__
        assert manager.active_run_id is None, module.__name__


def test_execute_streams_lines_and_records_outcome(monkeypatch):
    from avior_dedup.server import history
    from avior_dedup.server import subprocess_manager as sm

    logs: list[tuple[int, str]] = []
    finished: dict[str, object] = {}
    monkeypatch.setattr(history, "append_run_log",
                        lambda run_id, line: logs.append((run_id, line)))
    monkeypatch.setattr(
        history, "finish_run",
        lambda run_id, state, summary=None: finished.update(
            run_id=run_id, state=state, summary=summary),
    )

    class FakeProc:
        returncode = 0
        stdout = iter(["__STATUS__running\n", "line one\n", "\n"])

        def wait(self) -> None:
            pass

    captured: dict[str, object] = {}

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        captured["env"] = kwargs["env"]
        captured["cwd"] = kwargs["cwd"]
        return FakeProc()

    monkeypatch.setattr(sm.subprocess, "Popen", fake_popen)

    manager = sm.SubprocessRunManager("test")
    run = sm.SubprocessRun(run_id=7, state="running",
                           loop=asyncio.new_event_loop())
    manager.runs[7] = run
    manager.execute(7, ["python", "-m", "x"], env={"A": "1"}, cwd="/tmp",
                    summary={"output_file": "o.txt"})

    # argv/env/cwd are forwarded verbatim
    assert captured["argv"] == ["python", "-m", "x"]
    assert captured["env"]["A"] == "1"
    assert captured["env"]["PYTHONUNBUFFERED"] == "1"
    assert captured["cwd"] == "/tmp"
    # control lines and blanks are not persisted; real lines are
    assert logs == [(7, "line one")]
    assert finished["run_id"] == 7
    assert finished["state"] == "completed"
    assert finished["summary"] == {"output_file": "o.txt"}
    assert run.state == "completed"
    assert manager.active_run_id is None

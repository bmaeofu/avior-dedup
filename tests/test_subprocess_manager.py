"""The three CLI routers share ONE subprocess run manager."""

from __future__ import annotations

import asyncio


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

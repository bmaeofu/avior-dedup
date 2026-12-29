"""Scraper CLI exit codes.

A completed scan is exit 0 — including a scan that creates or updates zero
NFOs. Only a bad invocation or an exception/API-limit abort exits non-zero.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from avior_dedup.scraper.cli import _build_parser, main

_REPO = Path(__file__).resolve().parents[1]


def _invoke(monkeypatch, argv: list[str]) -> int:
    monkeypatch.setattr("sys.argv", ["scraper", *argv])
    with pytest.raises(SystemExit) as exc_info:
        main()
    return exc_info.value.code


def test_completed_scan_with_zero_created_nfos_exits_zero(tmp_path, monkeypatch):
    from movie_metadata import llm, llm_client

    calls = []

    def service(operation, payload=None):
        calls.append(operation)
        if operation == "tasks":
            return {"revision": 1, "independent_quotas": False, "paid": None, "tasks": [{
                "id": "decision", "name": "Decision", "kind": "decision", "steps": [{
                    "id": "offline-route", "api": "decisions", "model": "offline", "typed": True,
                    "timeout_seconds": 30, "parallelism": 1, "max_output_tokens": None, "allow_queries": False,
                }],
            }]}
        assert payload["id"] == "offline-route" and payload["input_text"] == "preflight"
        return {"model": "offline", "usage": {"total_tokens": 1},
                "answers": {"same_movie": {"type": "noul", "noul": 0.6}}}

    monkeypatch.setenv("LLM_SERVICE_URL", "http://llm-service.invalid")
    monkeypatch.setattr(llm, "_remote_preflight", None)
    monkeypatch.setattr(llm_client, "request", service)
    source = tmp_path / "empty"
    source.mkdir()
    output = tmp_path / "scraper_output.txt"

    code = _invoke(monkeypatch, [str(source), str(output)])

    assert code == 0
    assert calls == ["tasks", "decisions"]
    text = output.read_text(encoding="utf-8")
    assert "SUMMARY:" in text


def test_missing_source_directory_exits_one(tmp_path, monkeypatch):
    code = _invoke(monkeypatch, [str(tmp_path / "does-not-exist"),
                                 str(tmp_path / "out.txt")])
    assert code == 1


def test_llm_preflight_failure_aborts_with_code_two(tmp_path, monkeypatch, capsys):
    source = tmp_path / "empty"
    source.mkdir()
    output = tmp_path / "scraper_output.txt"

    def fail(*_args, **_kwargs):
        raise RuntimeError("No available LLM instance found for model 'm'")

    monkeypatch.setattr("avior_dedup.scraper.cli.ensure_llm_preflight", fail)

    code = _invoke(monkeypatch, [str(source), str(output)])

    assert code == 2
    assert "LLM preflight FAILED" in capsys.readouterr().out


def test_form_numeric_defaults_match_cli_defaults():
    # the web form's pre-filled numbers must be the CLI's argparse defaults —
    # a silent drift changes what a UI run does versus the documented CLI
    form = (_REPO / "frontend" / "src" / "views" / "ScraperView.vue")
    form_text = form.read_text(encoding="utf-8")
    declared = re.findall(r"flag: '(--[a-z-]+)'.*initial: '(\d+(?:\.\d+)?)'", form_text)
    assert len(declared) == 7, "ScraperView.vue must declare numeric flag defaults"

    parser = _build_parser()
    for flag, value in declared:
        dest = flag.lstrip("-").replace("-", "_")
        cli_default = parser.get_default(dest)
        assert cli_default is not None, f"scraper CLI has no flag {flag}"
        assert float(value) == float(cli_default), (
            f"{flag}: form default {value} != CLI default {cli_default}"
        )

"""Tests for the run-configuration header in add_rating output files."""

from __future__ import annotations

from movie_metadata.config import RunConfig

from avior_dedup.add_rating.scanner import search_path


def test_output_file_starts_with_run_config_header(tmp_path, capsys):
    source = tmp_path / "films"
    source.mkdir()
    output = tmp_path / "rating_output.txt"
    log = tmp_path / "addrating_test.log"

    cfg = RunConfig()
    cfg.print_score = True
    cfg.use_plot_similarity = False
    cfg.max_days = 0
    cfg.max_days_plot = 60

    search_path(str(source), str(output), cfg, log_file=str(log))

    text = output.read_text(encoding="utf-8")
    lines = text.splitlines()

    assert lines[2] == "Run-Konfiguration:"
    assert lines[3].startswith("  Quellverzeichnis: ")
    assert any(line == "  rekursiv: False" for line in lines)
    assert any(line == "  Score ausgeben: True" for line in lines)
    assert any(line == "  Plot-Vergleich (LLM): False" for line in lines)
    assert any(line == "  max_days: 0" for line in lines)
    assert any(line == "  max_days_plot: 60" for line in lines)
    assert any(line.startswith("  movie_nfo_lib: ") for line in lines)
    assert any(line.startswith("  LLM-Modelle: ") for line in lines)
    assert any(line.startswith("  Output-Datei: ") and str(output) in line for line in lines)

    log_text = log.read_text(encoding="utf-8")
    assert "Run-Konfiguration:" in log_text

    stdout = capsys.readouterr().out
    assert "Run-Konfiguration:" in stdout
    assert "  Quellverzeichnis: " in stdout

"""Tests for the LLM genre fallback: settings, prompt contract, parsing, cache."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from movie_metadata import llm_chat, llm_classification, llm_router
from avior_dedup.move_transcoded import llm_genre
from avior_dedup.move_transcoded.series import normalize_name
from avior_dedup.move_transcoded.config import Config
from avior_dedup.move_transcoded.transfer import run_transfer

CHAT_ANSWER = {
    "choices": [
        {"message": {"content": json.dumps({"assignments": [{"index": 1, "genre": "dok"}]})}}
    ]
}

ENV = {
    "LLM_CHAT_API": "openai",
    "LLM_CHAT_BASE_URL": "https://example.test/v1beta/openai",
    "LLM_CHAT_MODEL": "gemini-3.5-flash-lite",
    "LLM_CHAT_API_KEY": "test-key",
    "LLM_CHAT_REASONING_EFFORT": "none",
    "LLM_CHAT_RESULT_CHARS": "4000",
    "LLM_CHAT_TIMEOUT_SECONDS": "15",
    "LLM_CHAT_SLOW_TIMEOUT_SECONDS": "45",
    "LLM_CHAT_RPM": "0",          # no pacing in tests unless a test asks for it
}


class SettingsTests(unittest.TestCase):
    def test_disabled_without_base_url_or_model(self):
        self.assertFalse(llm_chat.Settings.from_env({}).enabled())
        self.assertFalse(
            llm_chat.Settings.from_env({"LLM_CHAT_BASE_URL": "http://x"}).enabled()
        )
        self.assertTrue(llm_chat.Settings.from_env(ENV).enabled())

    def test_chunk_size_from_env_is_bounded(self):
        self.assertEqual(llm_chat.Settings.from_env({}).chunk_size, 20)
        self.assertEqual(
            llm_chat.Settings.from_env({"LLM_CHAT_CHUNK_SIZE": "40"}).chunk_size, 40
        )
        self.assertEqual(
            llm_chat.Settings.from_env({"LLM_CHAT_CHUNK_SIZE": "500"}).chunk_size, 50
        )

    def test_explicit_paid_base_url_and_model_are_used(self):
        env = {**ENV, "LLM_CHAT_PAID_API_KEY": "paid",
               "LLM_CHAT_PAID_BASE_URL": "https://generativelanguage.googleapis.com/v1beta/openai",
               "LLM_CHAT_PAID_MODEL": "gemini-3.5-flash-lite"}
        paid = llm_chat.Settings.for_paid(env)
        self.assertEqual(paid.base_url, env["LLM_CHAT_PAID_BASE_URL"])
        self.assertEqual(paid.model, "gemini-3.5-flash-lite")
        self.assertEqual(paid.api_key, "paid")
        self.assertTrue(paid.fallback_ready())

    def test_paid_fallback_requires_explicit_base_url_and_model(self):
        base = {**ENV, "LLM_CHAT_PAID_API_KEY": "paid"}
        self.assertFalse(llm_chat.Settings.for_paid(base).fallback_ready())
        self.assertFalse(llm_chat.Settings.for_paid(
            {**base, "LLM_CHAT_PAID_BASE_URL": "https://paid.example/v1"}
        ).fallback_ready())
        self.assertFalse(llm_chat.Settings.for_paid(
            {**base, "LLM_CHAT_PAID_MODEL": "paid-model"}
        ).fallback_ready())

    def test_paid_fallback_requires_its_own_api_key(self):
        env = {**ENV,
               "LLM_CHAT_PAID_BASE_URL": "https://paid.example/v1",
               "LLM_CHAT_PAID_MODEL": "paid-model"}
        paid = llm_chat.Settings.for_paid(env)
        self.assertEqual(paid.api_key, "")
        self.assertFalse(paid.fallback_ready())

    def test_run_start_logs_the_explicit_paid_model(self):
        lines: list[str] = []
        env = {**ENV, "LLM_CHAT_PAID_API_KEY": "paid",
               "LLM_CHAT_PAID_BASE_URL": "https://paid.example/v1",
               "LLM_CHAT_PAID_MODEL": "paid-model"}
        choice = llm_chat.describe_paid_fallback(lines.append, env)
        self.assertEqual(choice.model, "paid-model")
        self.assertTrue(any(line.startswith("LLM PAID SELECTION: paid-model — configured")
                            for line in lines), lines)

    def test_start_distinguishes_configured_from_eligible_paid_model(self):
        env = {**ENV, "LLM_CHAT_PAID_API_KEY": "secret-key",
               "LLM_CHAT_PAID_BASE_URL": "https://example.test/v1?token=hidden",
               "LLM_CHAT_PAID_MODEL": ENV["LLM_CHAT_MODEL"]}
        lines = []
        llm_chat.describe_paid_fallback(lines.append, env)
        self.assertIn("same model", lines[0])
        self.assertNotIn("hidden", lines[0])
        self.assertNotIn("secret-key", lines[0])

    def test_run_start_reports_disabled_paid_fallback(self):
        lines: list[str] = []
        choice = llm_chat.describe_paid_fallback(
            lines.append, {**ENV, "LLM_CHAT_PAID_API_KEY": "paid"})
        self.assertFalse(choice.fallback_ready())
        self.assertTrue(any(line.startswith("LLM PAID SELECTION: disabled")
                            for line in lines), lines)

    def test_default_rpm_leaves_headroom_below_gemini_free_tier(self):
        self.assertEqual(llm_chat.Settings.from_env({}).rpm, 10)

    def test_defaults_and_overrides(self):
        settings = llm_chat.Settings.from_env(ENV)
        self.assertEqual(settings.api, "openai")
        self.assertEqual(settings.reasoning, "none")
        self.assertEqual(settings.timeout, 15.0)
        self.assertEqual(settings.slow_timeout, 45.0)
        self.assertEqual(settings.result_chars, 4000)
        self.assertIsNone(settings.num_ctx)

        custom = llm_chat.Settings.from_env(
            {**ENV, "LLM_CHAT_API": "Ollama", "LLM_CHAT_NUM_CTX": "8192",
             "LLM_CHAT_TIMEOUT_SECONDS": "7"}
        )
        self.assertEqual(custom.api, "ollama")
        self.assertEqual(custom.num_ctx, 8192)
        self.assertEqual(custom.timeout, 7.0)


class SuggestGenresTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {
            "AVIOR_DEDUP_CONFIG_DIR": self.tmp.name, **ENV,
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        from avior_dedup import config as app_config

        app_config.reload()
        app_config._CONFIG_DIR = None
        self.addCleanup(setattr, app_config, "_CONFIG_DIR", None)
        self.cfg = Config(media_root=os.path.join(self.tmp.name, "media"))
        self.lines: list[str] = []

    def _run(self, items, posts=None, env=None, stats=None):
        retry = patch.object(llm_chat, "RETRY_DELAY_SECONDS", 0)
        retry.start()
        self.addCleanup(retry.stop)
        if env:
            self.env.stop()
            self.env = patch.dict(os.environ, {
                "AVIOR_DEDUP_CONFIG_DIR": self.tmp.name, **ENV, **env,
            })
            self.env.start()
            self.addCleanup(self.env.stop)
        posts = posts if posts is not None else [CHAT_ANSWER]
        calls: list[dict] = []

        def fake_post(url, payload, headers, timeout):
            calls.append({"url": url, "payload": payload, "headers": headers,
                          "timeout": timeout})
            answer = posts[min(len(calls) - 1, len(posts) - 1)]
            if isinstance(answer, tuple):
                return answer
            return 200, json.dumps(answer)

        with patch.object(llm_chat, "_http_post", fake_post):
            verdicts = llm_genre.suggest_genres(
                items, self.cfg, set(self.cfg.genres), self.lines.append, stats=stats
            )
        return verdicts, calls

    def test_verdict_is_applied_and_request_carries_the_genre_menu(self):
        verdicts, calls = self._run(
            [("Fragwürdige Doku - Teil 1", "info=dokureihe zdf 2024")]
        )
        key = llm_genre.normalize_name("Fragwürdige Doku - Teil 1")
        self.assertEqual(verdicts[key].genre, "dok")
        self.assertEqual(len(calls), 1)
        body = calls[0]["payload"]
        self.assertEqual(calls[0]["url"], "https://example.test/v1beta/openai/chat/completions")
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(body["temperature"], 0)
        self.assertEqual(body["reasoning_effort"], "none")
        user = body["messages"][1]["content"]
        self.assertIn("Fragwürdige Doku - Teil 1", user)
        self.assertIn("- dok:", user)
        # excluded genres ARE offered: naming a film honestly beats forcing it
        # into a series, and the caller keeps it in the queue
        self.assertIn("- filme:", user)
        self.assertIn("- unterhaltung:", user)

    def test_verdicts_are_cached_per_model(self):
        items = [("Fragwürdige Doku - Teil 1", "")]
        self._run(items)
        # second call must not hit the API again
        verdicts, calls = self._run(items)
        self.assertEqual(calls, [])
        self.assertEqual([v.genre for v in verdicts.values()], ["dok"])

    def test_excluded_genre_is_returned_as_a_verdict(self):
        # the caller decides: films/shows are never moved but the answer is kept
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "filme",
                              "grund": "Spielfilm laut EPG"}]}
        )}}]}
        verdicts, _calls = self._run([("A Quiet Place Tag Eins", "")], posts=[answer])
        key = llm_genre.normalize_name("A Quiet Place Tag Eins")
        self.assertEqual(verdicts[key].genre, "filme")
        self.assertEqual(verdicts[key].reason, "Spielfilm laut EPG")
        self.assertTrue(any("-> filme — Spielfilm laut EPG" in line for line in self.lines))

    def test_unknown_genre_is_ignored(self):
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "spielshow"}]}
        )}}]}
        verdicts, _calls = self._run([("Irgendwas - Folge 1", "")], posts=[answer])
        self.assertEqual(verdicts, {})
        self.assertFalse(any(line.startswith("LLM GENRE:") for line in self.lines))

    def test_http_error_keeps_the_queue_and_does_not_raise(self):
        verdicts, _calls = self._run(
            [("Irgendwas - Folge 1", "")], posts=[(500, "boom")]
        )
        self.assertEqual(verdicts, {})
        self.assertTrue(any(line.startswith("LLM GENRE ERROR:") for line in self.lines))

    def test_unparsable_answer_is_tolerated(self):
        answer = {"choices": [{"message": {"content": "Keine Ahnung, eher Doku?"}}]}
        verdicts, _calls = self._run([("Irgendwas - Folge 1", "")], posts=[answer])
        self.assertEqual(verdicts, {})
        self.assertTrue(any(line.startswith("LLM GENRE ERROR:") for line in self.lines))

    def test_plot_text_is_sent_and_truncated(self):
        long_plot = "wort " * 200
        verdicts, calls = self._run([("Irgendwas - Folge 1", "info=x", long_plot)])
        self.assertEqual([v.genre for v in verdicts.values()], ["dok"])
        user = calls[0]["payload"]["messages"][1]["content"]
        self.assertIn('"beschreibung"', user)
        sent = json.loads(user.split("Aufnahmen:\n", 1)[1].split("\n\nAntworte", 1)[0])
        self.assertLessEqual(len(sent[0]["beschreibung"]), 400)
        self.assertTrue(sent[0]["beschreibung"].startswith("wort wort"))

    def test_plain_index_map_shape_is_accepted(self):
        answer = {"choices": [{"message": {"content": '{"1": "serien"}'}}]}
        verdicts, _calls = self._run([("Irgendwas - Folge 1", "")], posts=[answer])
        self.assertEqual([v.genre for v in verdicts.values()], ["serien"])

    def _answer_with_reason(self, genre, reason):
        return {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": genre, "grund": reason}]}
        )}}]}

    def test_reason_is_logged_and_cached(self):
        answer = self._answer_with_reason("dok", "Dokureihe laut EPG-Beschreibung")
        verdicts, _calls = self._run([("Fragwürdige Doku - Teil 1", "")], posts=[answer])
        key = llm_genre.normalize_name("Fragwürdige Doku - Teil 1")
        self.assertEqual(verdicts[key].reason, "Dokureihe laut EPG-Beschreibung")
        self.assertTrue(any(
            "LLM GENRE: Fragwürdige Doku - Teil 1 -> dok — Dokureihe laut "
            "EPG-Beschreibung" in line for line in self.lines), self.lines)
        self.assertTrue(any(line.startswith("LLM GENRE REQUEST:") for line in self.lines))
        self.assertTrue(any(line.startswith("LLM GENRE RESPONSE:") for line in self.lines))

        # the reason survives in the cache: second run asks nothing
        verdicts, calls = self._run([("Fragwürdige Doku - Teil 1", "")])
        self.assertEqual(calls, [])
        self.assertEqual(verdicts[key].reason, "Dokureihe laut EPG-Beschreibung")
        self.assertTrue(any(line.startswith("LLM GENRE CACHE:") for line in self.lines))

    def test_legacy_cache_without_reason_is_still_used(self):
        import os as _os

        path = _os.path.join(llm_genre.module_data_dir(), llm_genre.CACHE_NAME)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"model": "gemini-3.5-flash-lite",
                       "genres": {"fragwürdige doku - teil 1": "dok"}}, fh)
        verdicts, calls = self._run([("Fragwürdige Doku - Teil 1", "")])
        self.assertEqual(calls, [])
        self.assertEqual(verdicts[llm_genre.normalize_name("Fragwürdige Doku - Teil 1")].genre,
                         "dok")

    def test_unknown_is_logged_and_not_cached(self):
        answer = self._answer_with_reason("unknown", "Titel nennt weder Serie noch Genre")
        verdicts, _calls = self._run([("Sommerfest 2024", "")], posts=[answer])
        key = llm_genre.normalize_name("Sommerfest 2024")
        self.assertEqual(verdicts[key].genre, "unknown")
        self.assertEqual(verdicts[key].reason, "Titel nennt weder Serie noch Genre")
        self.assertTrue(any(
            "LLM GENRE UNKNOWN: Sommerfest 2024 — Titel nennt weder Serie noch "
            "Genre" in line for line in self.lines), self.lines)

        # not cached: the next scan asks again instead of freezing the negative
        _verdicts, calls = self._run([("Sommerfest 2024", "")])
        self.assertEqual(len(calls), 1)

    def test_many_items_are_sent_in_chunks(self):
        items = [(f"Sendung {i}", "") for i in range(1, 26)]
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "dok"}]}
        )}}]}
        verdicts, calls = self._run(items, posts=[answer])
        # 25 items at CHUNK_SIZE=20 -> 20 + 5
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(verdicts), 2)
        self.assertTrue(any("chunks=2" in line for line in self.lines), self.lines)
        self.assertTrue(any("chunk=1/2" in line for line in self.lines), self.lines)
        self.assertTrue(any("chunk=2/2" in line for line in self.lines), self.lines)

    def test_failing_chunk_keeps_the_verdicts_of_the_others(self):
        items = [(f"Sendung {i}", "") for i in range(1, 26)]
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "dok"}]}
        )}}]}
        # chunk 1 succeeds, chunk 2 fails twice (transient, then gives up)
        verdicts, calls = self._run(
            items, posts=[answer, (503, "overloaded"), (503, "overloaded")]
        )
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(verdicts), 1)
        self.assertTrue(any("failed_chunks=1" in line for line in self.lines), self.lines)

    def test_transient_answer_is_retried_once(self):
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "dok"}]}
        )}}]}
        verdicts, calls = self._run(
            [("Fragwürdige Doku - Teil 1", "")], posts=[(503, "overloaded"), answer]
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(verdicts), 1)
        self.assertTrue(any(line.startswith("LLM GENRE RETRY:") for line in self.lines))

    def test_requests_are_paced_to_the_rpm_limit(self):
        # Gemini free tier allows 15 rpm -> one request every 4 s
        waits: list[float] = []
        real_sleep = llm_chat.time.sleep

        def fake_sleep(seconds):
            waits.append(seconds)

        items = [(f"Sendung {i}", "") for i in range(1, 46)]  # 3 chunks
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "dok"}]}
        )}}]}
        llm_chat.time.sleep = fake_sleep
        try:
            _verdicts, calls = self._run(items, posts=[answer],
                                         env={"LLM_CHAT_RPM": "15"})
        finally:
            llm_chat.time.sleep = real_sleep
        self.assertEqual(len(calls), 3)
        # two gaps between three requests, each about 60/15 seconds
        self.assertEqual(len(waits), 2, waits)
        self.assertTrue(all(3.5 <= w <= 4.1 for w in waits), waits)

    def test_quota_exhaustion_aborts_the_run(self):
        items = [(f"Sendung {i}", "") for i in range(1, 46)]  # 3 chunks
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "dok"}]}
        )}}]}
        quota = (429, '{"error":{"message":"You exceeded your current quota"}}')
        verdicts, calls = self._run(items, posts=[answer, quota])
        # chunk 1 answered, then the run stops instead of retrying the rest
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(verdicts), 1)
        self.assertTrue(any(line.startswith("LLM GENRE ABORT:") for line in self.lines),
                        self.lines)
        self.assertTrue(any("failed_chunks=2" in line for line in self.lines), self.lines)

    def test_paid_model_finishes_when_the_free_model_hits_quota(self):
        items = [(f"Sendung {i}", "") for i in range(1, 46)]
        assignments = [
            {"index": index, "genre": "dok", "grund": "Doku laut EPG"}
            for index in range(1, 51)  # _parse_assignments drops unused indices
        ]
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": assignments})}}]}
        quota = (429, '{"error":{"message":"You exceeded your current quota"}}')
        stats: dict[str, int] = {}
        verdicts, calls = self._run(
            items,
            posts=[answer, quota, answer, answer],
            env={"LLM_CHAT_PAID_API_KEY": "paid-key",
                 "LLM_CHAT_PAID_BASE_URL": "https://paid.example/v1",
                 "LLM_CHAT_PAID_MODEL": "paid-model"},
            stats=stats,
        )
        self.assertEqual(len(calls), 4)
        self.assertEqual(len(verdicts), 45)
        self.assertEqual(stats["aborted"], 0)
        self.assertEqual(stats["failed_chunks"], 0)
        self.assertTrue(any(line.startswith("LLM GENRE FALLBACK:") for line in self.lines),
                        self.lines)
        self.assertTrue(any("paid-model" in line for line in self.lines),
                        self.lines)
        self.assertTrue(any(line.startswith("LLM GENRE FALLBACK COMPLETE:")
                            for line in self.lines), self.lines)
        self.assertTrue(os.path.exists(llm_genre._cache_path(
            llm_genre._fallback_cache_name(llm_genre.CACHE_NAME))))

    def test_rate_limit_without_quota_is_retried(self):
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "dok"}]}
        )}}]}
        clock = [1.0]
        with patch("time.monotonic", side_effect=lambda: clock[0]), \
                patch("time.sleep", side_effect=lambda delay: clock.__setitem__(0, clock[0] + delay)):
            verdicts, calls = self._run(
                [("Fragwürdige Doku - Teil 1", "")],
                posts=[(429, '{"error":{"message":"Resource exhausted: try again"}}'), answer],
            )
        self.assertGreaterEqual(clock[0], 61)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(verdicts), 1)

    def test_long_answer_is_parsed_instead_of_truncated(self):
        # 40 assignments with reasons exceed the old 4000-char cap; cutting
        # the JSON there lost the whole chunk in the deployed scan.
        assignments = [
            {"index": i + 1, "genre": "dok",
             "grund": "Dokumentation laut EPG-Beschreibung mit ausfuehrlichem Text"}
            for i in range(40)
        ]
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": assignments})}}]}
        clean = llm_chat.Settings.from_env({**ENV, "LLM_CHAT_RESULT_CHARS": "4000"})
        verdicts, calls = self._run(
            [(f"Sendung {i}", "") for i in range(1, 41)],
            posts=[answer], env={"LLM_CHAT_RESULT_CHARS": "4000",
                                 "LLM_CHAT_CHUNK_SIZE": "40"},
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(verdicts), 40)
        self.assertTrue(any(line.startswith("LLM GENRE LONG ANSWER:")
                            for line in self.lines))
        self.assertTrue(clean.result_chars == 4000)

    def test_disabled_feature_makes_no_request(self):
        with patch.dict(os.environ, {"LLM_CHAT_MODEL": ""}):
            verdicts, calls = self._run([("Irgendwas - Folge 1", "")])
        self.assertEqual(verdicts, {})
        self.assertEqual(calls, [])


class FakeDecisionEndpoint:
    api = "decisions"

    def __init__(self, answers=None, fail=None, model="gemini-decision-2"):
        self.model = model
        self.answers = answers or {}
        self.fail = fail
        self.calls = []

    def available(self):
        return True

    def decisions_batch(self, input_text, questions, *, wait=False, attempts=1, log=None):
        self.calls.append({
            "input_text": input_text,
            "questions": questions,
            "wait": wait,
            "attempts": attempts,
        })
        if self.fail is not None:
            raise self.fail
        return self.answers() if callable(self.answers) else self.answers


class DecisionGenreTests(unittest.TestCase):
    """The Decisions API is primary for genre routing; chat remains fallback."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lines: list[str] = []
        self.cfg = Config(media_root=os.path.join(self.tmp.name, "media"))
        self._set_env({})

    def _set_env(self, values):
        clean = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("LLM_CHAT_", "LLM_DECISION_"))
        }
        clean.update({"AVIOR_DEDUP_CONFIG_DIR": self.tmp.name, **values})
        patcher = patch.dict(os.environ, clean, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        from avior_dedup import config as app_config

        app_config.reload()
        app_config._CONFIG_DIR = None
        self.addCleanup(setattr, app_config, "_CONFIG_DIR", None)

    def _write_sidecar(self, name):
        root = os.path.join(self.tmp.name, "media")
        os.makedirs(root, exist_ok=True)
        video = os.path.join(root, name + ".mkv")
        open(video, "wb").close()
        base = os.path.join(root, name)
        with open(base + ".txt", "w", encoding="utf-8") as fh:
            fh.write(
                "Title=Fragwürdige Doku\n"
                "Info=Dokumentation Deutschland 2024\n"
                "Description=Eine Reise durch den Wald.\n"
                "Duration=00:44:00\n"
            )
        with open(base + ".nfo", "w", encoding="utf-8") as fh:
            fh.write(
                "<movie><title>Fragwürdige Doku</title><year>2024</year>"
                "<genre>Dokumentation</genre><genre>Natur</genre></movie>"
            )
        return video

    def _run(self, items, endpoint, video_paths=None, chat_posts=None, fallback=None):
        posts = list(chat_posts or [CHAT_ANSWER])

        def fake_post(*_args, **_kwargs):
            return 200, json.dumps(posts[0])

        endpoints = [endpoint] if fallback is None else [endpoint, fallback]
        with patch.object(llm_router, "load_configured_endpoints",
                          return_value=endpoints), \
                patch.object(llm_chat, "_http_post", side_effect=fake_post) as post:
            verdicts = llm_genre.suggest_genres(
                items, self.cfg, set(self.cfg.genres), self.lines.append,
                video_paths=video_paths,
            )
        return verdicts, post

    def test_decisions_are_primary_and_receive_rich_context_and_explicit_questions(self):
        stem = "Fragwürdige Doku - Teil 1"
        video = self._write_sidecar(stem)
        endpoint = FakeDecisionEndpoint(answers={
            "ser": {"type": "noul", "noul": 0.35},
            "dok": {"type": "noul", "noul": 0.91},
        })
        self._set_env({
            "LLM_CHAT_BASE_URL": "https://chat.example/v1",
            "LLM_CHAT_MODEL": "chat-model",
            "LLM_CHAT_API_KEY": "chat-key",
            "LLM_CHAT_RPM": "0",
        })

        verdicts, post = self._run(
            [(stem, "", "")], endpoint,
            video_paths={llm_genre.normalize_name(stem): video},
        )

        self.assertEqual(verdicts[llm_genre.normalize_name(stem)].genre, "dok")
        post.assert_not_called()
        self.assertEqual(len(endpoint.calls), 1)
        call = endpoint.calls[0]
        self.assertTrue(call["wait"])
        input_text = call["input_text"]
        self.assertTrue(input_text.startswith("1. Aufnahme: " + stem), input_text)
        self.assertIn("Titel: Fragwürdige Doku", input_text)
        self.assertIn("Info: Dokumentation Deutschland 2024", input_text)
        self.assertIn("Genre (Info): Dokumentation", input_text)
        self.assertIn("Land: deutschland", input_text)
        self.assertIn("Jahr: 2024", input_text)
        self.assertIn("Laufzeit: 44 min", input_text)
        self.assertIn("Beschreibung: Eine Reise durch den Wald.", input_text)
        self.assertIn("NFO-Genres: Dokumentation, Natur", input_text)
        questions = call["questions"]
        self.assertEqual(len(questions), len(self.cfg.genres))
        self.assertEqual(questions["dok"]["type"], "noul")
        self.assertIn("DokHD", questions["dok"]["instructions"])
        self.assertIn("Dokumentation", questions["dok"]["instructions"])
        self.assertEqual(questions["fil"]["type"], "noul")
        self.assertIn("Spielfilm", questions["fil"]["instructions"])
        self.assertIn("true_description", questions["dok"]["criteria"])

    def test_sidecar_reads_only_for_uncached_items(self):
        names = ["Doku Eins", "Doku Zwei", "Doku Drei"]
        paths = {llm_genre.normalize_name(s): self._write_sidecar(s) for s in names}
        items = [(s, "", "") for s in names]
        answer = {"type": "noul", "noul": 0.9}
        endpoint = FakeDecisionEndpoint(answers={"1_dok": answer, "2_dok": answer})
        with (
            patch.object(llm_genre, "extract_txt_metadata", wraps=llm_genre.extract_txt_metadata) as txt,
            patch.object(llm_genre, "_nfo_context", wraps=llm_genre._nfo_context) as nfo,
        ):
            for count, reads, requests in [(2, 2, 1), (2, 0, 1), (3, 1, 2)]:
                txt.reset_mock()
                nfo.reset_mock()
                verdicts, post = self._run(items[:count], endpoint, video_paths=paths)
                self.assertEqual(len(verdicts), count)
                self.assertEqual((txt.call_count, nfo.call_count), (reads, reads))
                self.assertEqual(len(endpoint.calls), requests)
                post.assert_not_called()
                endpoint.answers = {"dok": answer}

    def test_short_films_are_offered_as_films_to_decisions_and_chat(self):
        self._set_env(ENV)
        items = [("Geschwister - Ein letzter Wunsch - Animationskurzfilm,", "", ""),
                 ("Meier-Schmidt passt sich an - Animationskurzfilm,", "", "")]
        low = {"type": "noul", "noul": 0.2}
        endpoint = FakeDecisionEndpoint(answers={"1_fil": low, "2_fil": low})
        _, post = self._run(items, endpoint)
        questions = endpoint.calls[0]["questions"]
        messages = post.call_args.args[1]["messages"]
        film_menu = next(line for line in messages[1]["content"].splitlines() if line.startswith("- filme:"))
        for text in (questions["1_fil"]["instructions"], questions["2_fil"]["instructions"], film_menu):
            self.assertIn("Kurzfilm", text)
            self.assertIn("Animationskurzfilm", text)
        self.assertIn("Kurzfilm", messages[0]["content"])

    def test_cooking_shows_and_culinary_documentaries_have_distinct_prompts(self):
        self._set_env(ENV)
        endpoint = FakeDecisionEndpoint(answers={"dok": {"type": "noul", "noul": 0.1}})
        _, post = self._run([("Kochkunst mit Vincent Klink - Fondue", "", "")], endpoint)
        questions = endpoint.calls[0]["questions"]
        system, user = [message["content"] for message in post.call_args.args[1]["messages"]]
        menu = next(line for line in user.splitlines() if line.startswith("- unterhaltung:"))
        for term in ("Kochsendung", "Kochshow", "Backshow", "Kochwettbewerb"):
            self.assertIn(term, questions["unt"]["instructions"])
            self.assertIn(term, menu)
        self.assertIn("Esskultur", questions["dok"]["instructions"])
        self.assertIn("Wissensvermittlung", system)

    def test_decisions_run_without_chat_settings(self):
        endpoint = FakeDecisionEndpoint(answers={
            "dok": {"type": "noul", "noul": 0.88},
        })
        self._set_env({})
        verdicts, post = self._run([("Doku", "", "")], endpoint)
        self.assertEqual(verdicts[llm_genre.normalize_name("Doku")].genre, "dok")
        post.assert_not_called()

    def test_decision_failure_falls_back_to_chat(self):
        endpoint = FakeDecisionEndpoint(fail=RuntimeError("decision down"))
        self._set_env({
            **ENV,
        })
        stem = "Fragwürdige Doku - Teil 1"
        paths = {llm_genre.normalize_name(stem): self._write_sidecar(stem)}
        with (
            patch.object(llm_genre, "extract_txt_metadata", wraps=llm_genre.extract_txt_metadata) as txt,
            patch.object(llm_genre, "_nfo_context", wraps=llm_genre._nfo_context) as nfo,
        ):
            verdicts, post = self._run([(stem, "", "")], endpoint, video_paths=paths)
            self.assertEqual((txt.call_count, nfo.call_count), (1, 1))
        self.assertEqual(
            verdicts[llm_genre.normalize_name("Fragwürdige Doku - Teil 1")].genre,
            "dok",
        )
        self.assertTrue(post.called)
        self.assertTrue(any(line.startswith("LLM GENRE DECISION ERROR:")
                            for line in self.lines), self.lines)

    def test_second_decision_only_receives_unresolved_recordings(self):
        self._set_env(ENV)
        primary = FakeDecisionEndpoint(answers={
            "1_dok": {"type": "noul", "noul": 0.9},
            "2_kri": {"type": "noul", "noul": 0.2},
        })
        secondary = FakeDecisionEndpoint(model="gemini-decision-1", answers={
            "kri": {"type": "noul", "noul": 0.8},
        })
        items = [("Doku Eins", "", ""), ("Tatort Zwei", "", "")]
        for _ in range(2):
            verdicts, post = self._run(items, primary, fallback=secondary)
            post.assert_not_called()
            self.assertEqual(verdicts[llm_genre.normalize_name("Doku Eins")].genre, "dok")
            self.assertEqual(verdicts[llm_genre.normalize_name("Tatort Zwei")].genre, "krimi")
        self.assertEqual(len(primary.calls), 1)
        self.assertEqual(len(secondary.calls), 1)
        self.assertNotIn("Doku Eins", secondary.calls[0]["input_text"])
        self.assertIn("1. Aufnahme: Tatort Zwei", secondary.calls[0]["input_text"])

    def test_secondary_pools_unknowns_and_failed_batch_then_caches_results(self):
        self._set_env({**ENV, "LLM_CHAT_CHUNK_SIZE": "3"})
        names = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel"]
        items = [(name, "", "") for name in names]
        high = {"type": "noul", "noul": 0.9}
        low = {"type": "noul", "noul": 0.1}
        primary = FakeDecisionEndpoint(answers=Mock(side_effect=[
            {"1_dok": high, "2_dok": low, "3_dok": high},
            {"1_dok": high, "2_dok": high, "3_dok": low},
            RuntimeError("primary unavailable"),
        ]))
        secondary = FakeDecisionEndpoint(model="gemini-decision-1", answers=Mock(side_effect=[
            {"1_kri": high, "2_ser": high, "3_kri": high},
            {"ser": high},
        ]))
        expected = dict(zip(map(normalize_name, names), [
            "dok", "krimi", "dok", "dok", "dok", "serien", "krimi", "serien",
        ]))

        for _ in range(2):
            verdicts, post = self._run(items, primary, fallback=secondary)
            self.assertEqual(len(primary.calls), 3)
            self.assertEqual(
                [call["input_text"].splitlines() for call in secondary.calls],
                [["1. Aufnahme: Bravo", "2. Aufnahme: Foxtrot", "3. Aufnahme: Golf"],
                 ["1. Aufnahme: Hotel"]],
            )
            post.assert_not_called()
            self.assertEqual({key: value.genre for key, value in verdicts.items()}, expected)

    def test_real_transport_logs_model_and_remaining_budget(self):
        from movie_metadata.llm_provider import ConfiguredEndpoint

        endpoint = ConfiguredEndpoint("decisions", "https://example.test", "decision-test", "test-key",
                                      rpm=190, tpm=48000, rpd=10000)
        response = Mock(status_code=200, headers={})
        response.json.return_value = {
            "answers": {"dok": {"type": "noul", "noul": 0.9}},
            "usage": {"total_tokens": 1750},
        }
        with patch("movie_metadata.llm_provider.requests.post", return_value=response):
            verdicts, post = self._run([("Natur", "", "")], endpoint)
        post.assert_not_called()
        self.assertEqual(verdicts[normalize_name("Natur")].genre, "dok")
        budget = next(line for line in self.lines if "TPM=46250" in line)
        for field in ("model=decision-test", "chunk=1/1", "1750", "RPM=189", "RPD=9999"):
            self.assertIn(field, budget)

    def test_decision_requests_are_serial_by_default(self):
        self._set_env({"LLM_CHAT_CHUNK_SIZE": "1"})
        threads = set()

        def answer(probability):
            threads.add(threading.current_thread())
            return {"dok": {"type": "noul", "noul": probability}}

        primary = FakeDecisionEndpoint(answers=lambda: answer(0.1))
        secondary = FakeDecisionEndpoint(model="gemini-decision-1", answers=lambda: answer(0.9))
        items = [("Alpha", "", ""), ("Bravo", "", "")]
        verdicts, post = self._run(items, primary, fallback=secondary)
        post.assert_not_called()
        self.assertEqual(len(verdicts), 2)
        self.assertEqual((len(primary.calls), len(secondary.calls)), (2, 2))
        self.assertEqual(len(threads), 1)

    def test_independent_quotas_overlap_secondary_with_next_primary(self):
        self._set_env({"LLM_CHAT_CHUNK_SIZE": "1", "LLM_DECISION_INDEPENDENT_QUOTAS": "1"})
        next_primary = threading.Event()
        first_secondary = threading.Event()
        timeouts = []
        high = {"type": "noul", "noul": 0.9}

        def primary_answer():
            if len(primary.calls) == 1:
                return {"dok": {"type": "noul", "noul": 0.1}}
            next_primary.set()
            if not first_secondary.wait(timeout=2):
                timeouts.append("primary finished before secondary started")
            return {"dok": high}

        def secondary_answer():
            first_secondary.set()
            if not next_primary.wait(timeout=2):
                timeouts.append("secondary finished before next primary started")
            return {"kri": high}

        primary = FakeDecisionEndpoint(answers=primary_answer)
        secondary = FakeDecisionEndpoint(model="gemini-decision-1", answers=secondary_answer)
        verdicts, post = self._run([("Alpha", "", ""), ("Bravo", "", "")],
                                   primary, fallback=secondary)
        post.assert_not_called()
        self.assertEqual(timeouts, [])
        self.assertEqual((len(primary.calls), len(secondary.calls)), (2, 1))
        self.assertEqual({key: value.genre for key, value in verdicts.items()},
                         {normalize_name("Alpha"): "krimi", normalize_name("Bravo"): "dok"})

    def test_chat_only_after_both_decisions_are_inconclusive(self):
        self._set_env(ENV)
        low = {"dok": {"type": "noul", "noul": 0.1}}
        for i, failure in enumerate((None, RuntimeError("unavailable"))):
            with self.subTest(failure=failure):
                primary = FakeDecisionEndpoint(answers=low)
                secondary = FakeDecisionEndpoint(model="gemini-decision-1", answers=low, fail=failure)
                stem = f"Offene Aufnahme {i}"
                verdicts, post = self._run([(stem, "", "")], primary, fallback=secondary)
                self.assertEqual(len(secondary.calls), 1)
                post.assert_called_once()
                self.assertEqual(verdicts[llm_genre.normalize_name(stem)].genre, "dok")

    def test_confident_primary_skips_second_decision_and_chat(self):
        self._set_env(ENV)
        primary = FakeDecisionEndpoint(answers={"dok": {"type": "noul", "noul": 0.5}})
        secondary = FakeDecisionEndpoint(model="gemini-decision-1")
        verdicts, post = self._run([("Doku", "", "")], primary, fallback=secondary)
        self.assertEqual(verdicts[llm_genre.normalize_name("Doku")].genre, "dok")
        self.assertEqual(secondary.calls, [])
        post.assert_not_called()

    def test_preflight_explains_chain_and_routes_unresolved_items_to_each_model(self):
        self._set_env({
            **ENV,
            "LLM_CHAT_PAID_BASE_URL": "https://paid.example/v1",
            "LLM_CHAT_PAID_MODEL": ENV["LLM_CHAT_MODEL"],
            "LLM_CHAT_PAID_API_KEY": "paid-secret",
        })
        low = {"dok": {"type": "noul", "noul": 0.2}}
        primary = FakeDecisionEndpoint(low, model="first-classifier")
        secondary = FakeDecisionEndpoint(low, model="next-classifier")
        secondary.api = "systemone"
        verdicts, post = self._run([("Doku", "", "")], primary, fallback=secondary)

        self.assertEqual(verdicts[normalize_name("Doku")].genre, "dok")
        self.assertEqual(len(primary.calls), 1)
        self.assertEqual(len(secondary.calls), 1)
        post.assert_called_once()
        preflight = "\n".join(line for line in self.lines
                              if line.startswith("LLM GENRE PREFLIGHT:"))
        chat = ENV["LLM_CHAT_MODEL"]
        self.assertLess(preflight.index(primary.model), preflight.index(secondary.model))
        self.assertLess(preflight.index(secondary.model), preflight.index(chat))
        self.assertIn("paid", preflight.lower())
        self.assertIn("same model", preflight.lower())
        routes = [line for line in self.lines if line.startswith("LLM GENRE ROUTE:")]
        for model in (secondary.model, chat):
            self.assertTrue(any(model in line and "unresolved" in line.lower()
                                for line in routes), routes)
        for secret in (ENV["LLM_CHAT_API_KEY"], "paid-secret"):
            self.assertNotIn(secret, "\n".join(self.lines))

    def test_bad_endpoint_does_not_disable_healthy_decision_model(self):
        for invalid, valid in (("primary", "fallback"), ("fallback", "primary")):
            with self.subTest(invalid=invalid):
                env = dict(ENV)
                for name, prefix in (("primary", "LLM_DECISION_"), ("fallback", "LLM_DECISION_FALLBACK_")):
                    env.update({prefix + "API": "unsupported" if name == invalid else "decisions",
                                prefix + "MODEL": name, prefix + "API_KEY": "private-key",
                                prefix + "BASE_URL": "https://example.test/v1"})
                self._set_env(env)
                answer = Mock(status_code=200, headers={})
                answer.json.return_value = {"answers": {"dok": {"type": "noul", "noul": 0.9}}}
                with patch("movie_metadata.llm_provider.requests.post", return_value=answer) as decision, \
                        patch.object(llm_chat, "_http_post") as chat:
                    verdicts = llm_genre.suggest_genres([(valid, "", "")], self.cfg, {"dok"}, self.lines.append)
                decision.assert_called_once()
                self.assertEqual(decision.call_args.kwargs["json"]["model"], valid)
                self.assertEqual(verdicts[normalize_name(valid)].genre, "dok")
                chat.assert_not_called()
                self.assertTrue(any("CONFIG ERROR" in line and invalid in line for line in self.lines))
                self.assertNotIn("private-key", "\n".join(self.lines))

    def test_runtime_exhausts_keys_before_chat_and_recovers_on_next_batch(self):
        env = {**ENV, "LLM_CHAT_CHUNK_SIZE": "1"}
        for name, prefix in (("primary", "LLM_DECISION_"), ("fallback", "LLM_DECISION_FALLBACK_")):
            env.update({prefix + "API": "decisions", prefix + "MODEL": name,
                        prefix + "API_KEY": name + "-key0", prefix + "API_KEY_1": name + "-key1",
                        prefix + "BASE_URL": "https://example.test/v1"})
        self._set_env(env)
        calls = []

        def post(url, *, json, headers, timeout, allow_redirects):
            self.assertFalse(allow_redirects)
            calls.append(("first" if "First" in json["input"] else "next", headers["x-goog-api-key"]))
            if "First" in json["input"]:
                return Mock(status_code=503, headers={})
            result = Mock(status_code=200, headers={})
            result.json.return_value = {"answers": {"kri": {"type": "noul", "noul": 0.9}}}
            return result

        def chat(*args):
            calls.append("chat")
            return 200, json.dumps(CHAT_ANSWER)

        with patch("movie_metadata.llm_provider.requests.post", side_effect=post), \
                patch.object(llm_chat, "_http_post", side_effect=chat):
            verdicts = llm_genre.suggest_genres([("First", "", ""), ("Next", "", "")], self.cfg,
                                               set(self.cfg.genres), self.lines.append)
        self.assertEqual(calls[-1], "chat")
        first = [key for name, key in calls[:-1] if name == "first"]
        self.assertCountEqual(first[:2], ["primary-key0", "primary-key1"])
        self.assertEqual(first[2:], ["fallback-key0", "fallback-key1"])
        recovered = [key for name, key in calls[:-1] if name == "next"]
        self.assertEqual(len(recovered), 1)
        self.assertTrue(recovered[0].startswith("primary-"))
        self.assertEqual(verdicts[normalize_name("First")].genre, "dok")
        self.assertEqual(verdicts[normalize_name("Next")].genre, "krimi")

    def test_throttled_projects_yield_to_chat_without_sleeping_or_skipping_later_recovery(self):
        env = {**ENV, "LLM_CHAT_CHUNK_SIZE": "1"}
        for name, prefix in (("primary", "LLM_DECISION_"), ("fallback", "LLM_DECISION_FALLBACK_")):
            env.update({prefix + "API": "decisions", prefix + "MODEL": name,
                        prefix + "API_KEY": name + "-key0", prefix + "API_KEY_1": name + "-key1",
                        prefix + "BASE_URL": "https://example.test/v1"})
        self._set_env(env)
        calls = []
        clock = [1.0]

        def post(url, *, json, headers, timeout, allow_redirects):
            self.assertFalse(allow_redirects)
            calls.append(headers["x-goog-api-key"])
            if clock[0] < 60:
                return Mock(status_code=429, headers={"Retry-After": "60"})
            result = Mock(status_code=200, headers={})
            result.json.return_value = {"answers": {"kri": {"type": "noul", "noul": 0.9}}}
            return result

        def chat(*args):
            calls.append("chat")
            if calls.count("chat") == 2:
                clock[0] = 62.0
            return 200, json.dumps(CHAT_ANSWER)

        items = [(title, "", "") for title in ("First", "During cooldown", "Recovered")]
        with patch("movie_metadata.llm_provider.requests.post", side_effect=post), \
                patch("time.monotonic", side_effect=lambda: clock[0]), \
                patch("time.sleep", side_effect=AssertionError("unexpected wait")) as sleep, \
                patch.object(llm_chat, "_http_post", side_effect=chat):
            verdicts = llm_genre.suggest_genres(items, self.cfg, set(self.cfg.genres), self.lines.append)
        sleep.assert_not_called()
        self.assertCountEqual(calls[:2], ["primary-key0", "primary-key1"])
        self.assertCountEqual(calls[2:4], ["fallback-key0", "fallback-key1"])
        self.assertEqual(calls[4:6], ["chat", "chat"])
        self.assertEqual(len(calls), 7)
        self.assertTrue(calls[6].startswith("primary-"))
        self.assertEqual(verdicts[normalize_name("Recovered")].genre, "krimi")

    def test_chat_quota_and_pacing_are_shared_across_fallback_batches(self):
        self._set_env({**ENV, "LLM_CHAT_CHUNK_SIZE": "1", "LLM_CHAT_RPM": "10"})
        primary = FakeDecisionEndpoint(fail=RuntimeError("down"))
        stats = {}
        now = [1.0]
        calls = []

        def chat(*args):
            calls.append(now[0])
            return (200, json.dumps(CHAT_ANSWER)) if len(calls) == 1 else (429, "You exceeded your current quota")

        with patch.object(llm_router, "load_configured_endpoints", return_value=[primary]), \
                patch.object(llm_chat, "_http_post", side_effect=chat), \
                patch("time.monotonic", side_effect=lambda: now[0]), \
                patch("time.sleep", side_effect=lambda seconds: now.__setitem__(0, now[0] + seconds)):
            llm_genre.suggest_genres([("A", ""), ("B", ""), ("C", "")], self.cfg,
                                      set(self.cfg.genres), self.lines.append, stats=stats)
        self.assertEqual(calls, [1.0, 7.0])
        self.assertEqual(stats["aborted"], 1)
        self.assertEqual(stats["failed_chunks"], 2)

    def test_invalid_decision_configuration_explains_chat_route_without_leaking_secret(self):
        self._set_env({**ENV, "LLM_DECISION_API_KEY": "decision-secret"})
        with patch.object(llm_router, "load_configured_endpoints",
                          side_effect=ValueError("Invalid key: decision-secret")), \
                patch.object(llm_chat, "_http_post",
                             return_value=(200, json.dumps(CHAT_ANSWER))) as post:
            verdicts = llm_genre.suggest_genres(
                [("Doku", "", "")], self.cfg, set(self.cfg.genres), self.lines.append,
            )

        self.assertEqual(verdicts[normalize_name("Doku")].genre, "dok")
        post.assert_called_once()
        self.assertTrue(any(line.startswith("LLM GENRE ROUTE:")
                            and ENV["LLM_CHAT_MODEL"] in line
                            and "configuration error" in line.lower()
                            for line in self.lines), self.lines)
        self.assertNotIn("decision-secret", "\n".join(self.lines))

    def test_low_decision_probability_is_not_a_verdict_and_chat_can_answer(self):
        endpoint = FakeDecisionEndpoint(answers={
            "kri": {"type": "noul", "noul": 0.1},
            "dok": {"type": "noul", "noul": 0.2},
        })
        self._set_env({**ENV})
        answer = _answer([{"index": 1, "genre": "serien", "grund": "Chat-Fallback"}])
        verdicts, post = self._run(
            [("Irgendwas - Folge 1", "", "")], endpoint,
            chat_posts=[answer],
        )
        self.assertEqual(
            verdicts[llm_genre.normalize_name("Irgendwas - Folge 1")].genre,
            "serien",
        )
        self.assertTrue(post.called)
        self.assertTrue(any(line.startswith("LLM GENRE UNKNOWN:") for line in self.lines),
                        self.lines)

    def test_low_decision_probability_without_chat_stays_unresolved(self):
        endpoint = FakeDecisionEndpoint(answers={
            "kri": {"type": "noul", "noul": 0.1},
            "dok": {"type": "noul", "noul": 0.2},
        })
        self._set_env({})
        verdicts, post = self._run([("Offen", "", "")], endpoint)
        self.assertEqual(verdicts, {})
        post.assert_not_called()
        self.assertTrue(any(line.startswith("LLM GENRE UNKNOWN:") for line in self.lines),
                        self.lines)

    def _prepare_transfer(self):
        media = os.path.join(self.tmp.name, "media")
        source = os.path.join(media, "transcoded", "HD720")
        os.makedirs(source)
        for root in ("KrimiHD", "SerienHD", "DokHD"):
            os.makedirs(os.path.join(media, "tv", root))
        stem = "Rätselhaft - Teil 1"
        open(os.path.join(source, stem + ".mkv"), "wb").close()
        with open(os.path.join(source, stem + ".txt"), "w", encoding="utf-8") as fh:
            fh.write(
                "Title=Rätselhaft\n"
                "Info=Unbekannt Deutschland 2024\n"
                "Description=Eine merkwürdige Begegnung im Wald.\n"
            )
        return media

    def test_systemone_resolves_low_confidence_decisions_before_chat(self):
        self._check_mixed_protocols("decisions", "systemone")

    def test_decisions_resolve_low_confidence_systemone_before_chat(self):
        self._check_mixed_protocols("systemone", "decisions")

    def _check_mixed_protocols(self, primary, fallback):
        models = {
            "decisions": "gemini-decision-2",
            "systemone": "nvidia/nemotron-3.5-decision-8b",
        }
        urls = {
            "decisions": "https://generativelanguage.googleapis.com/v1beta",
            "systemone": "https://integrate.api.nvidia.com/v1/systemone",
        }
        env = dict(ENV)
        for prefix, api in (("LLM_DECISION_", primary), ("LLM_DECISION_FALLBACK_", fallback)):
            env.update({
                prefix + "API": api,
                prefix + "BASE_URL": urls[api],
                prefix + "MODEL": models[api],
                prefix + "API_KEY": api + "-secret",
            })
        self._set_env(env)
        items = [("Alpha", "", ""), ("Bravo", "", ""), ("Charlie", "", "")]
        calls = []

        def post(url, *, json, headers, timeout, allow_redirects):
            self.assertFalse(allow_redirects)
            calls.append((url, json, headers))
            # Bravo is settled; the fallback must reindex Alpha and Charlie.
            scores = ({"1_dok": 0.2, "2_dok": 0.97, "3_kri": 0.3}
                      if json["model"] == models[primary] else {"1_kri": 0.92, "2_dok": 0.91})
            response = Mock(status_code=200, headers={})
            response.json.return_value = {
                "answers": {key: {"type": "noul", "noul": scores.get(key, 0.01)}
                            for key in json["questions"]},
                "usage": {"input_tokens": 90, "output_tokens": 12},
            }
            return response

        with patch("movie_metadata.llm_provider.requests.post", side_effect=post), \
                patch.object(llm_chat, "_http_post") as chat:
            for _ in range(2):
                self.lines.clear()
                verdicts = llm_genre.suggest_genres(
                    items, self.cfg, {"dok", "krimi"}, self.lines.append,
                )
                chat.assert_not_called()
                self.assertEqual([body["model"] for _, body, _ in calls],
                                 [models[primary], models[fallback]], self.lines)
                self.assertEqual([verdicts[normalize_name(name)].genre for name, _, _ in items],
                                 ["krimi", "dok", "dok"])

        self.assertTrue(any(line.startswith("LLM GENRE ROUTE:") and "cache" in line.lower()
                            for line in self.lines), self.lines)
        url, body, headers = calls[0 if primary == "systemone" else 1]
        self.assertEqual(url, urls["systemone"])
        self.assertEqual(headers["Authorization"], "Bearer systemone-secret")
        self.assertNotIn("input", body)
        self.assertIn("Alpha", body["state"])
        self.assertIn("Charlie", body["state"])
        self.assertEqual("Bravo" in body["state"], primary == "systemone")
        for question in body["questions"].values():
            self.assertEqual(set(question["criteria"]), {"true", "false"})

    def test_transfer_retries_each_decision_model_with_its_other_key_before_fallback(self):
        media = self._prepare_transfer()
        env = {}
        for prefix, model in (("LLM_DECISION_", "primary"), ("LLM_DECISION_FALLBACK_", "secondary")):
            env.update({
                prefix + "API": "decisions",
                prefix + "BASE_URL": "https://example.test",
                prefix + "MODEL": model,
                prefix + "API_KEY": model + "-secret-0",
                prefix + "API_KEY_1": model + "-secret-1",
            })
        self._set_env(env)
        calls = []

        def post(url, *, json, headers, timeout, allow_redirects):
            self.assertFalse(allow_redirects)
            model = json["model"]
            key = headers["x-goog-api-key"]
            calls.append((model, key))
            if key.endswith("-0"):
                return Mock(status_code=429, headers={"Retry-After": "60"})
            # Only the secondary model is confident enough to route this recording.
            response = Mock(status_code=200, headers={})
            response.json.return_value = {
                "answers": {"dok": {"type": "noul", "noul": 0.1 if model == "primary" else 0.9}},
            }
            return response

        with patch("movie_metadata.llm_provider.requests.post", side_effect=post), \
                patch("movie_metadata.llm_provider.time.sleep", side_effect=AssertionError("unexpected wait")), \
                patch.object(llm_router, "DECISION_ATTEMPTS", 1), \
                patch.object(llm_chat, "_http_post") as chat:
            summary = run_transfer(
                self.cfg, self.lines.append,
                os.path.join(media, "moveplan.txt"), set(self.cfg.genres),
            )
        self.assertEqual(calls, [
            ("primary", "primary-secret-0"), ("primary", "primary-secret-1"),
            ("secondary", "secondary-secret-0"), ("secondary", "secondary-secret-1"),
        ])
        chat.assert_not_called()
        self.assertEqual(summary["planned"], 1, self.lines)
        logs = "\n".join(self.lines)
        self.assertIn("LLM GENRE: Rätselhaft - Teil 1 -> dok", logs)
        self.assertIn("Key 0", logs)
        self.assertIn("Key 1", logs)
        for _, key in calls:
            self.assertNotIn(key, logs)

    def test_transfer_sends_sidecar_context_to_decision(self):
        media = self._prepare_transfer()
        endpoint = FakeDecisionEndpoint(answers={
            "dok": {"type": "noul", "noul": 0.88},
        })
        self._set_env({})
        lines: list[str] = []
        with patch.object(llm_router, "load_configured_endpoints",
                          return_value=[endpoint]):
            summary = run_transfer(
                Config(media_root=media), lines.append,
                os.path.join(media, "moveplan.txt"), set(Config().genres),
            )
        self.assertEqual(summary["planned"], 1, lines)
        self.assertTrue(any("LLM GENRE: Rätselhaft - Teil 1 -> dok" in line
                            for line in lines), lines)
        self.assertEqual(len(endpoint.calls), 1)
        input_text = endpoint.calls[0]["input_text"]
        self.assertIn("Titel: Rätselhaft", input_text)
        self.assertIn("Info: Unbekannt Deutschland 2024", input_text)
        self.assertIn("Beschreibung: Eine merkwürdige Begegnung im Wald.", input_text)

    def test_multiple_items_prefix_question_keys_with_entry_number(self):
        endpoint = FakeDecisionEndpoint(answers={
            "1_dok": {"type": "noul", "noul": 0.9},
            "2_kri": {"type": "noul", "noul": 0.8},
        })
        self._set_env({})
        items = [("Doku Eins", "", ""), ("Tatort Zwei", "", "")]
        verdicts, post = self._run(items, endpoint)
        self.assertEqual(verdicts[llm_genre.normalize_name("Doku Eins")].genre, "dok")
        self.assertEqual(verdicts[llm_genre.normalize_name("Tatort Zwei")].genre, "krimi")
        self.assertIn("1_dok", endpoint.calls[0]["questions"])
        self.assertIn("2_kri", endpoint.calls[0]["questions"])
        self.assertNotIn("dok", endpoint.calls[0]["questions"])
        post.assert_not_called()

    def test_three_letter_codes_stay_unique_for_colliding_genres(self):
        offered = ["krimi", "krimi2", "dok"]
        questions = llm_classification.questions_for(llm_genre._question_templates(offered, self.cfg), 1)
        self.assertEqual(set(questions), {"krimi", "krimi2", "dok"})

    def test_decision_verdict_is_cached_separately_from_chat(self):
        endpoint = FakeDecisionEndpoint(answers={
            "dok": {"type": "noul", "noul": 0.88},
        })
        self._set_env({})
        items = [("Doku", "", "")]
        verdicts, _post = self._run(items, endpoint)
        self.assertEqual(verdicts[llm_genre.normalize_name("Doku")].genre, "dok")
        self.assertEqual(len(endpoint.calls), 1)

        second, _post = self._run(items, endpoint)
        self.assertEqual(second[llm_genre.normalize_name("Doku")].genre, "dok")
        self.assertEqual(len(endpoint.calls), 1)
        self.assertTrue(any(line.startswith("LLM GENRE CACHE:") for line in self.lines),
                        self.lines)


def _answer(assignments):
    return {"choices": [{"message": {"content": json.dumps({"assignments": assignments})}}]}


class WeakKeywordTests(unittest.TestCase):
    """Keyword-only genre guesses ask the LLM before they are planned."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.media = os.path.join(self.tmp.name, "media")
        self.source = os.path.join(self.media, "transcoded", "HD720")
        os.makedirs(self.source)
        for root in ("KrimiHD", "SerienHD", "DokHD", "MusikvideosHD"):
            os.makedirs(os.path.join(self.media, "tv", root))
        self.cfg = Config(media_root=self.media)
        self._env(os.environ)

    def _env(self, target, **overrides):
        env = patch.dict(target, {"AVIOR_DEDUP_CONFIG_DIR": self.tmp.name,
                                  **ENV, **overrides})
        env.start()
        self.addCleanup(env.stop)
        # config_dir() memoizes: without the reset the cache of a previous test
        # (or of a real run) would answer this test's verdicts.
        from avior_dedup import config as app_config

        app_config.reload()
        app_config._CONFIG_DIR = None
        self.addCleanup(setattr, app_config, "_CONFIG_DIR", None)

    def _write(self, name):
        open(os.path.join(self.source, name), "w").close()

    def _run(self, assignments, posts=None):
        self.plan_path = os.path.join(self.media, "moveplan.txt")
        self.lines: list[str] = []
        answers = list(posts or [_answer(assignments)])
        self.calls = 0

        self.requests: list[dict] = []

        def fake_post(_url, payload, _headers, _timeout):
            self.calls += 1
            self.requests.append(payload)
            return 200, json.dumps(answers[min(self.calls - 1, len(answers) - 1)])

        with patch.object(llm_chat, "_http_post", fake_post):
            summary = run_transfer(self.cfg, self.lines.append, self.plan_path,
                                   set(self.cfg.genres))
        plan = [
            line.strip()
            for line in open(self.plan_path, encoding="utf-8")
            if "|" in line and not line.startswith("#")
        ]
        return summary, plan

    def test_keyword_guess_is_overridden_by_the_llm(self):
        # 'konzert' is a filename keyword -> musik (a guess, not a verdict)
        self._write("Das große Konzert der Ländermusik.mkv")
        summary, plan = self._run([{"index": 1, "genre": "dok"}])
        self.assertEqual(summary["weak"], 1)
        self.assertEqual(summary["llm_overridden"], 1)
        self.assertEqual(summary["planned"], 1)
        self.assertTrue(plan[0].endswith(os.path.join("DokHD", "DokHD5"))
                        or plan[0].endswith("DokHD"), plan[0])
        self.assertTrue(any("LLM GENRE OVERRIDE: Das große Konzert" in line
                            for line in self.lines), self.lines)

    def test_confirmed_keyword_guess_keeps_its_target(self):
        self._write("Das große Konzert der Ländermusik.mkv")
        summary, plan = self._run([{"index": 1, "genre": "musik"}])
        self.assertEqual(summary["llm_overridden"], 0)
        self.assertEqual(summary["planned"], 1)
        self.assertTrue(plan[0].endswith("MusikvideosHD"), plan[0])
        self.assertTrue(any("LLM bestätigt" in line for line in self.lines), self.lines)

    def test_llm_unknown_queues_even_with_rule_fallback(self):
        # 'unknown' is an answer, not an absence: never fall back to the keyword
        self._write("Das große Konzert der Ländermusik.mkv")
        summary, plan = self._run([{"index": 1, "genre": "unknown"}])
        self.assertEqual(summary["weak"], 1)
        self.assertEqual(summary["planned"], 0)
        self.assertEqual(summary["queued"], 1)
        self.assertEqual(plan, [])
        self.assertTrue(any("LLM unsure" in line for line in self.lines), self.lines)

    def test_unconfirmed_keyword_guess_can_queue_instead(self):
        self.cfg.weak_genre_fallback = "queue"
        self._write("Das große Konzert der Ländermusik.mkv")
        summary, plan = self._run([{"index": 1, "genre": "unknown"}])
        self.assertEqual(summary["planned"], 0)
        self.assertEqual(summary["queued"], 1)
        self.assertEqual(plan, [])

    def test_override_reason_is_logged(self):
        self._write("Das große Konzert der Ländermusik.mkv")
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "dok",
                              "grund": "Dokumentation über Blasmusik"}]})}}]}
        summary, plan = self._run([{"index": 1, "genre": "dok"}], posts=[answer])
        self.assertEqual(summary["llm_overridden"], 1)
        self.assertTrue(any(
            "LLM GENRE OVERRIDE: Das große Konzert der Ländermusik: keyword "
            "rule 'musik' -> dok — Dokumentation über Blasmusik" in line
            for line in self.lines), self.lines)
        self.assertTrue(any("LLM GENRE SUMMARY:" in line for line in self.lines))

    def test_plot_description_reaches_the_model(self):
        # the .txt Description= is often the only genre hint
        # 'Sommerfest' matches no curated title rule, so the Info= keyword
        # decides (weak) and the plot travels along as the deciding hint.
        self._write("Sommerfest.mkv")
        with open(os.path.join(self.source, "Sommerfest.txt"),
                  "w", encoding="utf-8") as fh:
            fh.write("Title=Sommerfest\n"
                     "Info=Volksmusik\n"
                     "Description=Aufzeichnung aus dem Festspielhaus mit "
                     "Blasmusik und Chören.\n")
        self._run([{"index": 1, "genre": "musik"}])
        user = self.requests[0]["messages"][1]["content"]
        self.assertIn("beschreibung", user)
        # EPG fields reach the model casefolded (same as the rule pipeline)
        self.assertIn("blasmusik und ch", user)
        self.assertIn("volksmusik", user)

    def test_excluded_verdict_queues_a_weak_target(self):
        self._write("Das große Konzert der Ländermusik.mkv")
        summary, plan = self._run([{"index": 1, "genre": "filme"}])
        self.assertEqual(summary["planned"], 0)
        self.assertEqual(summary["queued"], 1)
        self.assertEqual(plan, [])
        self.assertTrue(any("LLM: 'filme'" in line for line in self.lines), self.lines)

    def test_strong_target_asks_no_llm(self):
        # an existing series dir is evidence, not a guess
        os.makedirs(os.path.join(self.media, "tv", "KrimiHD", "SOKO"))
        self._write("SOKO Wismar - Ein Wolf kommt selten allein.mkv")
        summary, plan = self._run([{"index": 1, "genre": "dok"}])
        self.assertEqual(self.calls, 0)
        self.assertEqual(summary["weak"], 0)
        self.assertEqual(summary["planned"], 1)
        self.assertTrue(plan[0].endswith(os.path.join("KrimiHD", "SOKO")), plan[0])


class TransferIntegrationTests(unittest.TestCase):
    def test_queued_recording_is_planned_by_the_llm_verdict(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        media = os.path.join(tmp.name, "media")
        source = os.path.join(media, "transcoded", "HD720")
        os.makedirs(source)
        os.makedirs(os.path.join(media, "tv", "KrimiHD"))
        os.makedirs(os.path.join(media, "tv", "SerienHD"))
        open(os.path.join(source, "Fragwürdige Doku - Teil 1.mkv"), "w").close()

        cfg = Config(media_root=media)
        env = patch.dict(os.environ, {
            "AVIOR_DEDUP_CONFIG_DIR": tmp.name, **ENV,
        })
        env.start()
        self.addCleanup(env.stop)
        from avior_dedup import config as app_config

        app_config.reload()
        app_config._CONFIG_DIR = None
        self.addCleanup(setattr, app_config, "_CONFIG_DIR", None)

        lines: list[str] = []
        with patch.object(
            llm_chat, "_http_post",
            lambda *args, **kwargs: (200, json.dumps(CHAT_ANSWER)),
        ):
            summary = run_transfer(
                cfg, lines.append, os.path.join(media, "moveplan.txt"), set(cfg.genres)
            )

        self.assertEqual(summary["llm"], 1)
        self.assertEqual(summary["planned"], 1)
        self.assertEqual(summary["queued"], 0)
        plan = [
            line.strip()
            for line in open(os.path.join(media, "moveplan.txt"), encoding="utf-8")
            if "|" in line and not line.startswith("#")
        ]
        self.assertEqual(len(plan), 1)
        self.assertTrue(plan[0].endswith(os.path.join("DokHD", "DokHD5")) or
                        plan[0].endswith("DokHD"), plan[0])
        self.assertTrue(any("LLM GENRE: Fragwürdige Doku - Teil 1 -> dok" in line
                            for line in lines), lines)


if __name__ == "__main__":
    unittest.main()

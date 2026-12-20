"""Tests for the LLM genre fallback: settings, prompt contract, parsing, cache."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from avior_dedup.move_transcoded import llm_genre
from avior_dedup.move_transcoded.config import Config
from avior_dedup.move_transcoded.transfer import run_transfer

CHAT_ANSWER = {
    "choices": [
        {"message": {"content": json.dumps({"assignments": [{"index": 1, "genre": "dok"}]})}}
    ]
}

GO_CATALOG = {"data": [
    {
        "id": "expensive-go", "type": "chat", "name": "Expensive",
        "api": {"chat-completions": {"base_url": "https://opencode.ai/inference/go/openai/v1"}},
        "go": {"monthly_usage": {"go": 20}, "limited_regions": False, "training": False},
        "cost": {"text": {"input": {"price": 1.0}, "output": {"price": 2.0}}},
    },
    {
        "id": "cheap-go", "type": "chat", "name": "Cheap",
        "api": {"chat-completions": {"base_url": "https://opencode.ai/inference/go/openai/v1"}},
        "go": {"monthly_usage": {"go": 100}, "limited_regions": False, "training": False},
        "cost": {"text": {"input": {"price": 0.1}, "output": {"price": 0.2}}},
    },
    {
        "id": "no-allowance", "type": "chat", "name": "No allowance",
        "api": {"chat-completions": {"base_url": "https://opencode.ai/inference/go/openai/v1"}},
        "go": {"monthly_usage": {"go": 0}, "limited_regions": False, "training": False},
        "cost": {"text": {"input": {"price": 0.01}, "output": {"price": 0.01}}},
    },
]}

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
        self.assertFalse(llm_genre.Settings.from_env({}).enabled())
        self.assertFalse(
            llm_genre.Settings.from_env({"LLM_CHAT_BASE_URL": "http://x"}).enabled()
        )
        self.assertTrue(llm_genre.Settings.from_env(ENV).enabled())

    def test_chunk_size_from_env_is_bounded(self):
        self.assertEqual(llm_genre.Settings.from_env({}).chunk_size, 20)
        self.assertEqual(
            llm_genre.Settings.from_env({"LLM_CHAT_CHUNK_SIZE": "40"}).chunk_size, 40
        )
        self.assertEqual(
            llm_genre.Settings.from_env({"LLM_CHAT_CHUNK_SIZE": "500"}).chunk_size, 50
        )

    def test_paid_model_is_chosen_dynamically_from_the_go_catalog(self):
        env = {**ENV, "LLM_CHAT_PAID_API_KEY": "paid",
               "LLM_CHAT_PAID_BASE_URL": "https://wrong.example/v1"}
        with patch.object(llm_genre, "_fetch_go_models", return_value=GO_CATALOG):
            paid = llm_genre.Settings.for_paid(env)
        self.assertEqual(paid.api, "openai")
        self.assertEqual(paid.model, "cheap-go")
        self.assertEqual(paid.base_url, "https://opencode.ai/inference/go/openai/v1")
        self.assertTrue(paid.fallback_ready())
        self.assertNotEqual(paid.api_key, ENV["LLM_CHAT_API_KEY"])

    def test_ineligible_explicit_paid_model_is_replaced(self):
        env = {**ENV, "LLM_CHAT_PAID_API_KEY": "paid",
               "LLM_CHAT_PAID_MODEL": "deepseek-v4.1-flash-fast"}
        with patch.object(llm_genre, "_fetch_go_models", return_value=GO_CATALOG):
            paid = llm_genre.Settings.for_paid(env)
        self.assertEqual(paid.model, "cheap-go")

    def test_explicit_paid_model_is_ignored_in_favour_of_cheapest(self):
        env = {**ENV, "LLM_CHAT_PAID_API_KEY": "paid",
               "LLM_CHAT_PAID_MODEL": "expensive-go"}
        with patch.object(llm_genre, "_fetch_go_models", return_value=GO_CATALOG):
            paid = llm_genre.Settings.for_paid(env)
        self.assertEqual(paid.model, "cheap-go")
        self.assertEqual(paid.base_url, "https://opencode.ai/inference/go/openai/v1")

    def test_catalog_request_identifies_the_client(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(
            GO_CATALOG).encode("utf-8")
        with patch.object(llm_genre.urllib.request, "urlopen",
                          return_value=response) as urlopen:
            catalog = llm_genre._fetch_go_models()
        self.assertEqual(catalog, GO_CATALOG)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("User-agent"), llm_genre.USER_AGENT)

    def test_go_chat_request_sends_user_agent_and_session(self):
        settings = llm_genre.Settings.from_env({
            **ENV,
            "LLM_CHAT_BASE_URL": "https://opencode.ai/inference/go/openai/v1",
            "LLM_CHAT_MODEL": "hy4-flash",
            "LLM_CHAT_API_KEY": "paid-key",
        })
        answer = json.dumps({"choices": [{"message": {"content": "{}"}}]})
        with patch.object(llm_genre, "_post_with_timeouts",
                          return_value=(200, answer)) as post:
            llm_genre._ask(settings, [{"role": "user", "content": "hi"}])
        headers = post.call_args.args[2]
        self.assertEqual(headers["User-Agent"], llm_genre.USER_AGENT)
        self.assertEqual(headers["x-opencode-session"], llm_genre.GO_SESSION)

    def test_run_start_logs_the_selected_paid_model(self):
        lines: list[str] = []
        with patch.object(llm_genre, "_fetch_go_models", return_value=GO_CATALOG):
            choice = llm_genre.describe_paid_fallback(lines.append, ENV)
        self.assertEqual(choice["model"], "cheap-go")
        self.assertTrue(any(line.startswith("LLM PAID SELECTION: cheap-go")
                            for line in lines), lines)

    def test_paid_settings_fall_back_when_catalog_is_unavailable(self):
        env = {**ENV, "LLM_CHAT_PAID_API_KEY": "paid"}
        with patch.object(llm_genre, "_fetch_go_models", return_value=None):
            paid = llm_genre.Settings.for_paid(env)
        self.assertEqual(paid.model, "hy4-flash")
        self.assertEqual(paid.base_url, "https://opencode.ai/inference/go/openai/v1")
        self.assertTrue(paid.fallback_ready())

    def test_auto_sentinel_never_reaches_the_api(self):
        # compose defaults LLM_CHAT_PAID_MODEL/BASE_URL to "auto"; with the
        # Go catalog unreachable the bundled defaults must be used instead of
        # sending a placeholder model name
        env = {**ENV, "LLM_CHAT_PAID_API_KEY": "paid",
               "LLM_CHAT_PAID_MODEL": "auto",
               "LLM_CHAT_PAID_BASE_URL": "auto"}
        with patch.object(llm_genre, "_fetch_go_models", return_value=None):
            choice = llm_genre.go_model_choice(env)
            paid = llm_genre.Settings.for_paid(env)
        self.assertEqual(choice["model"], "hy4-flash")
        self.assertEqual(choice["source"], "default")
        self.assertEqual(paid.model, "hy4-flash")
        self.assertEqual(paid.base_url, "https://opencode.ai/inference/go/openai/v1")
        self.assertNotEqual(paid.model, "auto")
        self.assertNotEqual(paid.base_url, "auto")
        # the sentinel also disables a settings pair, never enables one
        sentinel = llm_genre.Settings.from_env({
            "LLM_CHAT_BASE_URL": "auto", "LLM_CHAT_MODEL": "auto"})
        self.assertFalse(sentinel.enabled())

    def test_defaults_and_overrides(self):
        settings = llm_genre.Settings.from_env(ENV)
        self.assertEqual(settings.api, "openai")
        self.assertEqual(settings.reasoning, "none")
        self.assertEqual(settings.timeout, 15.0)
        self.assertEqual(settings.slow_timeout, 45.0)
        self.assertEqual(settings.result_chars, 4000)
        self.assertIsNone(settings.num_ctx)

        custom = llm_genre.Settings.from_env(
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
        llm_genre.RETRY_DELAY_SECONDS = 0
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

        with patch.object(llm_genre, "_http_post", fake_post), \
                patch.object(llm_genre, "_fetch_go_models", return_value=GO_CATALOG):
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
        real_sleep = llm_genre.time.sleep

        def fake_sleep(seconds):
            waits.append(seconds)

        items = [(f"Sendung {i}", "") for i in range(1, 46)]  # 3 chunks
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "dok"}]}
        )}}]}
        llm_genre.time.sleep = fake_sleep
        try:
            _verdicts, calls = self._run(items, posts=[answer],
                                         env={"LLM_CHAT_RPM": "15"})
        finally:
            llm_genre.time.sleep = real_sleep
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
            env={"LLM_CHAT_PAID_API_KEY": "paid-key"},
            stats=stats,
        )
        self.assertEqual(len(calls), 4)
        self.assertEqual(len(verdicts), 45)
        self.assertEqual(stats["aborted"], 0)
        self.assertEqual(stats["failed_chunks"], 0)
        self.assertTrue(any(line.startswith("LLM GENRE FALLBACK:") for line in self.lines),
                        self.lines)
        self.assertTrue(any("cheap-go" in line for line in self.lines),
                        self.lines)
        self.assertTrue(any(line.startswith("LLM GENRE FALLBACK COMPLETE:")
                            for line in self.lines), self.lines)
        self.assertTrue(os.path.exists(llm_genre._cache_path(
            llm_genre._fallback_cache_name(llm_genre.CACHE_NAME))))

    def test_rate_limit_without_quota_is_retried(self):
        answer = {"choices": [{"message": {"content": json.dumps(
            {"assignments": [{"index": 1, "genre": "dok"}]}
        )}}]}
        verdicts, calls = self._run(
            [("Fragwürdige Doku - Teil 1", "")],
            posts=[(429, '{"error":{"message":"Resource exhausted: try again"}}'), answer],
        )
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
        clean = llm_genre.Settings.from_env({**ENV, "LLM_CHAT_RESULT_CHARS": "4000"})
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

        with patch.object(llm_genre, "_http_post", fake_post):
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
            llm_genre, "_http_post",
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

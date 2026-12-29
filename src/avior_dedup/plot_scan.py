"""One recording of lookahead, and only while a Decisions fallback is in flight."""

from __future__ import annotations

import os
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from io import StringIO
from threading import Event
from typing import Callable, TextIO, TypeVar

from movie_metadata import llm
from movie_metadata.config import RunConfig

Result = TypeVar('Result')


class OrderedPlotScan:
    """Keep the scanner in charge of committing results, logs and errors in order.

    A worker releases the scanner when it finishes or sends a secondary request.
    Only the latter allows another file to start early. That file may read and
    compare, but must call before_plot_write() before its first side effect.
    """

    def __init__(self, cfg: RunConfig, outfile: TextIO | None, log_file: TextIO | None):
        self.cfg = cfg
        self.outfile = outfile
        self.log_file = log_file
        self._pool: ThreadPoolExecutor | None = None
        self._finish: Callable[[], None] | None = None
        self._stem = ''

    def __enter__(self) -> OrderedPlotScan:
        if self.cfg.use_plot_similarity and llm.independent_decisions_enabled():
            self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='plot')
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._pool is not None:
            try:
                self.flush()
            finally:
                self._pool.shutdown()

    def flush(self) -> None:
        finish, self._finish = self._finish, None
        if finish is not None:
            finish()

    def submit(
        self,
        path: str,
        process: Callable[[str, TextIO | None, TextIO | None, RunConfig], Result],
        completed: Callable[[str, Result | None, Exception | None], None],
    ) -> None:
        if self._pool is None:
            try:
                result = process(path, self.outfile, self.log_file, self.cfg)
            except Exception as error:
                completed(path, None, error)
            else:
                completed(path, result, None)
            return

        stem = os.path.normcase(os.path.splitext(path)[0])
        if self._finish is not None and self._stem == stem:
            self.flush()  # e.g. Film.mkv and Film.mp4 share Film.nfo
        gate: Future[None] | None = Future() if self._finish is not None else None
        ready = Event()
        out_buffer = StringIO() if gate is not None and self.outfile is not None else None
        log_buffer = StringIO() if gate is not None and self.log_file is not None else None

        def before_write() -> None:
            if gate is not None:
                gate.result()

        def run() -> Result:
            with llm.plot_comparison_scope(ready.set, before_write):
                return process(path, out_buffer or self.outfile, log_buffer or self.log_file, replace(self.cfg))

        future = self._pool.submit(run)
        future.add_done_callback(lambda _: ready.set())
        if gate is not None:
            try:
                self.flush()
            except BaseException:
                # A fatal previous result must not release a speculative write.
                gate.cancel()
                raise
            gate.set_result(None)

        def finish() -> None:
            error = future.exception()
            if out_buffer is not None and self.outfile is not None:
                self.outfile.write(out_buffer.getvalue())
            if log_buffer is not None and self.log_file is not None:
                self.log_file.write(log_buffer.getvalue())
            if error is not None and not isinstance(error, Exception):
                raise error
            completed(path, None if error else future.result(), error)

        self._stem = stem
        self._finish = finish
        ready.wait()
        if future.done():
            self.flush()

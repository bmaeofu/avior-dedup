"""Pydantic-validated CLI configuration for the add_rating pipeline.

The processing layer keeps working with the library's ``RunConfig`` dataclass
(``movie_metadata.config``); this model is the typed, validated boundary
between the CLI arguments and that pipeline.  ``to_run_config()`` maps every
field onto the library dataclass so processing behavior stays unchanged.
"""

from pydantic import BaseModel, Field

from movie_metadata.config import RunConfig


class AddRatingConfig(BaseModel):
    """CLI configuration with Pydantic validation.

    Field names match the argparse flags (minus the leading ``--``) so the
    parser can construct this model directly from ``vars(args)``.
    """

    # --- Positional arguments -------------------------------------------
    source_dir: str = Field(default=".", description="Directory to scan for .nfo files")
    output_file: str = Field(
        default="rating_output.txt", description="Output file for results"
    )
    log_file: str | None = Field(
        default=None,
        description="Log file path (default: <source_dir>/addrating_log.txt)",
    )

    # --- Numeric thresholds ---------------------------------------------
    max_days: int | None = Field(
        default=None, ge=0, description="Max days since last update (None = always process)"
    )
    max_days_plot: int | None = Field(
        default=None,
        ge=0,
        description="Max days for reusing a stored plot similarity score",
    )
    low_score_threshold: float = Field(
        default=12.0, gt=0, description="Threshold for low-score checks"
    )
    year_diff_threshold: int = Field(
        default=3, ge=0, description="Threshold for year-difference rescrape decisions"
    )
    plot_min_words: int = Field(
        default=10, ge=1, description="Minimum meaningful plot length in words"
    )
    plot_llm_threshold: float = Field(
        default=0.80,
        ge=0.0,
        le=1.0,
        description="Minimum LLM plot similarity for relaxed fallback candidates",
    )
    llm_candidate_min_score: float = Field(
        default=3.0, gt=0, description="Minimum score for LLM plot comparison"
    )
    max_tokens_deep: int = Field(
        default=100, ge=1, description="Start token budget for deep LLM calls"
    )

    # --- Boolean flags ---------------------------------------------------
    all_nfo_ok: bool = False
    nfostatus_reset: bool = False
    print_score: bool = False
    remove_ratings: bool = False
    update_nfo: bool = False
    recursive: bool = False
    use_plot_similarity: bool = True
    write_plot_comparison_data: bool = False
    remove_orphan_md: bool = False
    clean_nfo_filenames: bool = False
    enable_rescraping: bool = False
    print_change_reason: bool = False
    print_recognized_meta_data: bool = False
    yearless_fallback: bool = False
    multilevel_query: bool = False

    # --- Selftest --------------------------------------------------------
    selftest_log_extraction: bool = False
    selftest_dir: str = Field(
        default="Test/extraction of description",
        description="Directory with .log/.mkv.log files for the selftest",
    )

    # --- Conversion ------------------------------------------------------
    def to_run_config(self) -> RunConfig:
        """Map this validated config onto the library's ``RunConfig``.

        The processing pipeline (search_path/addrating2xmlfile and the
        ``movie_metadata`` functions) consumes ``RunConfig`` unchanged; this
        method is the only translation point.
        """
        return RunConfig(
            max_days=self.max_days,
            max_days_plot=self.max_days_plot,
            low_score_threshold=self.low_score_threshold,
            year_diff_threshold=self.year_diff_threshold,
            plot_min_words=self.plot_min_words,
            plot_llm_threshold=self.plot_llm_threshold,
            all_nfo_ok=self.all_nfo_ok,
            nfostatus_reset=self.nfostatus_reset,
            print_score=self.print_score,
            remove_ratings=self.remove_ratings,
            update_nfo=self.update_nfo,
            recursive=self.recursive,
            use_plot_similarity=self.use_plot_similarity,
            write_plot_comparison_data=self.write_plot_comparison_data,
            remove_orphan_md=self.remove_orphan_md,
            clean_nfo_filenames=self.clean_nfo_filenames,
            enable_rescraping=self.enable_rescraping,
            print_change_reason=self.print_change_reason,
            print_recognized_meta_data=self.print_recognized_meta_data,
            llm_candidate_min_score=self.llm_candidate_min_score,
            max_tokens_deep=self.max_tokens_deep,
            yearless_fallback=self.yearless_fallback,
            multilevel_query=self.multilevel_query,
        )

import pytest

from scripts.fuzz_dataset_readers import run_fuzz_campaign


def test_parser_mutation_campaign_has_only_bounded_safe_outcomes():
    first = run_fuzz_campaign(
        iterations=60,
        seed=123456,
        max_file_bytes=8192,
    )
    second = run_fuzz_campaign(
        iterations=60,
        seed=123456,
        max_file_bytes=8192,
    )

    assert first == second
    assert first["safe_outcomes"] == 60
    assert first["unexpected_outcomes"] == 0
    assert sum(first["accepted"].values()) + sum(first["rejected"].values()) == 60
    assert set(first["accepted"]) | set(first["rejected"]) <= {"csv", "json", "jsonl"}


def test_parser_mutation_campaign_rejects_unbounded_iteration_counts():
    with pytest.raises(ValueError, match="between 1 and 2,000"):
        run_fuzz_campaign(iterations=2001)


def test_parser_mutation_campaign_rejects_oversized_input_budget():
    with pytest.raises(ValueError, match="between 1 byte and 1 MiB"):
        run_fuzz_campaign(iterations=1, max_file_bytes=1_048_577)

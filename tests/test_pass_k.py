from evals.e2e.pass_k import mcnemar, summarize


def test_pass_k_needs_every_run_right_and_consistency_only_the_same_answer():
    expected = {"a": "approve", "b": "hold", "c": "reject"}
    runs = [
        {"a": "approve", "b": "hold", "c": "hold"},
        {"a": "approve", "b": "approve", "c": "hold"},
        {"a": "approve", "b": "hold", "c": "hold"},
    ]
    summary = summarize(runs, expected)
    assert summary["pass_k"] == 1  # only a is right every time
    assert summary["consistent"] == 2  # a, and c (wrong, but the same each time)
    assert summary["false_approve_any_run"] == 1  # b was approved once
    assert summary["pass_at_1"] == round(5 / 9, 4)
    assert set(summary["flaky"]) == {"b", "c"}


def test_exact_mcnemar():
    assert mcnemar(0, 0) == 1.0
    assert mcnemar(5, 0) == 0.0625
    assert mcnemar(3, 3) == 1.0

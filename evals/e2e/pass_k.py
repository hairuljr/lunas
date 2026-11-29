"""pass^k (SPEC §2: decisions the same in 3 runs, target >= 95%) from k independent runs.

    uv run python -m evals.e2e.pass_k --lunas RUN.json RUN.json RUN.json \
        [--baseline RUN.json RUN.json RUN.json]

Each RUN.json is an eval run saved in evals/runs/: `node-*.json` from evals.node.run for
lunas, `baseline-*.json` from evals.baseline.react. Make each run independent with its
own fresh cache directory (`--cache evals/cache/pass_k/lunas/run2` for lunas,
`--cache --cache-dir evals/cache/pass_k/baseline/run2` for the baseline): a run that
replays another run's replies is the same sample twice, and this script refuses runs
that replayed anything.

Per system: pass@1 (mean accuracy over runs), pass^k (invoices right in every run),
consistency (the same decision in every run, right or not), and false approvals in any
run. Between systems: exact McNemar on pass^k, invoice by invoice.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from math import comb
from pathlib import Path

from data.generate import load_ground_truth
from lunas.config import Settings

RUNS_DIR = Path(__file__).resolve().parents[1] / "runs"


def _decisions(path: Path) -> tuple[dict[str, str | None], int, str]:
    """Decision per invoice id, how many results came from a cache, and provider/model."""
    run = json.loads(path.read_text(encoding="utf-8"))
    source = f"{run.get('provider')}/{run.get('model')}"
    if "decision_end_to_end" in run:  # lunas, evals.node.run
        per_invoice = run["decision_end_to_end"].get("per_invoice")
        if per_invoice is None:
            sys.exit(f"{path.name} has no per-invoice decisions: rerun it with this version")
        return per_invoice, run.get("replies", {}).get("replayed", 0), source
    return (  # baseline, evals.baseline.react
        {row["id"]: row["decision"] for row in run["invoices"]},
        run.get("invoices_from_cache", 0),
        source,
    )


def mcnemar(only_first: int, only_second: int) -> float:
    """Exact two-sided McNemar p-value on the discordant pairs."""
    n = only_first + only_second
    if n == 0:
        return 1.0
    tail = sum(comb(n, i) for i in range(min(only_first, only_second) + 1)) / 2**n
    return min(1.0, 2 * tail)


def right_in_each_run(runs: list[dict[str, str | None]], expected: dict[str, str]) -> dict:
    return {i: [run.get(i) == expected[i] for run in runs] for i in sorted(expected)}


def summarize(runs: list[dict[str, str | None]], expected: dict[str, str]) -> dict:
    ids = sorted(expected)
    right = right_in_each_run(runs, expected)
    must_not_pay = [i for i in ids if expected[i] != "approve"]
    return {
        "runs": len(runs),
        "invoices": len(ids),
        "pass_at_1": round(sum(sum(r) for r in right.values()) / (len(ids) * len(runs)), 4),
        "pass_k": sum(all(r) for r in right.values()),
        "consistent": sum(len({run.get(i) for run in runs}) == 1 for i in ids),
        "false_approve_any_run": sum(
            any(run.get(i) == "approve" for run in runs) for i in must_not_pay
        ),
        "must_not_pay": len(must_not_pay),
        "flaky": {
            i: [run.get(i) for run in runs]
            for i in ids
            if len({run.get(i) for run in runs}) > 1 or not all(right[i])
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lunas", nargs="+", type=Path, default=[])
    parser.add_argument("--baseline", nargs="+", type=Path, default=[])
    parser.add_argument("--split", default="test")
    parser.add_argument(
        "--allow-resumed",
        nargs="*",
        type=Path,
        default=[],
        help="runs that resumed from their own cache directory after an interruption (each "
        "result still measured once, live, and shared with no other run)",
    )
    args = parser.parse_args()

    expected = {
        r.id: r.expected_decision.value for r in load_ground_truth(Settings().data_dir, args.split)
    }
    report: dict = {"split": args.split, "systems": {}}
    passed: dict[str, dict[str, bool]] = {}
    for system, paths in (("lunas", args.lunas), ("baseline", args.baseline)):
        if not paths:
            continue
        runs, sources = [], set()
        for path in paths:
            decisions, replayed, source = _decisions(path)
            sources.add(source)
            if replayed and path not in args.allow_resumed:
                sys.exit(f"{path.name} replayed {replayed} results from a cache: not independent")
            runs.append(decisions)
        if len(sources) > 1:
            sys.exit(f"{system}: runs from different providers or models {sorted(sources)}")
        summary = summarize(runs, expected)
        passed[system] = {i: all(r) for i, r in right_in_each_run(runs, expected).items()}
        report["systems"][system] = {
            "files": [p.name for p in paths],
            "source": sources.pop(),
            "resumed": [p.name for p in paths if p in args.allow_resumed],
            **summary,
        }
        print(
            f"{system:<9} pass@1 {summary['pass_at_1']:.3f}  pass^{summary['runs']} "
            f"{summary['pass_k']}/{summary['invoices']}  consistent "
            f"{summary['consistent']}/{summary['invoices']}  false approvals in any run "
            f"{summary['false_approve_any_run']}/{summary['must_not_pay']}"
        )
        for invoice, decisions in summary["flaky"].items():
            print(f"    {invoice} expected {expected[invoice]}: {decisions}")
    if len(passed) == 2:
        a, b = passed["lunas"], passed["baseline"]
        only_lunas = sum(a[i] and not b[i] for i in a)
        only_baseline = sum(b[i] and not a[i] for i in a)
        p = mcnemar(only_lunas, only_baseline)
        report["mcnemar_pass_k"] = {
            "only_lunas": only_lunas,
            "only_baseline": only_baseline,
            "p": p,
        }
        print(
            f"pass^k, lunas only {only_lunas}, baseline only {only_baseline}: McNemar p = {p:.4f}"
        )
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    out = RUNS_DIR / f"pass_k-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

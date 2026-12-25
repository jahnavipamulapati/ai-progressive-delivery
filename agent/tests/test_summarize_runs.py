import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "scripts" / "summarize-runs.py"
spec = importlib.util.spec_from_file_location("summarize_runs", SCRIPT)
summarize_runs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summarize_runs)

RUN = """bad release commit: abc   t0: 2026-01-01T00:00:00Z
+  {sync}s  Argo CD synced the bad release
+  10s  canary started (rollout phase Progressing)
+  {abort}s  rollout ABORTED by canary analysis (phase Degraded)
+ 100s  alert SampleAppCanaryAborted is pending
+ 130s  alert SampleAppCanaryAborted is firing
+ 150s  agent diagnosis completed
"""


def test_medians_and_ranges_come_from_the_timeline_files(tmp_path):
    (tmp_path / "a-timeline.txt").write_text(RUN.format(sync=10, abort=70))
    (tmp_path / "b-timeline.txt").write_text(RUN.format(sync=12, abort=80) + "recovery +   9s  rollout Healthy again\n")
    (tmp_path / "c-timeline.txt").write_text(RUN.format(sync=11, abort=90))
    table = summarize_runs.summarise(tmp_path)
    assert "Runs found: 3" in table
    assert "| Canary analysis aborted the rollout | 3 | 80 | 70-90 |" in table
    assert "| Argo CD synced the bad release | 3 | 11 | 10-12 |" in table
    assert "| After revert: rollout Healthy again | 1 | 9 | 9-9 |" in table
    assert "| After revert: alert cleared | 0 | n/a | n/a |" in table


def test_an_even_number_of_runs_uses_the_midpoint(tmp_path):
    (tmp_path / "a-timeline.txt").write_text(RUN.format(sync=10, abort=70))
    (tmp_path / "b-timeline.txt").write_text(RUN.format(sync=10, abort=75))
    assert "| 2 | 72.5 | 70-75 |" in summarize_runs.summarise(tmp_path)


def test_another_alert_going_pending_first_is_not_mistaken_for_the_canary_alert(tmp_path):
    (tmp_path / "a-timeline.txt").write_text(
        "+  10s  Argo CD synced the bad release\n"
        "+  81s  alert SampleAppErrorBudgetSlowBurn is pending\n"
        "+ 116s  alert SampleAppCanaryAborted is pending\n"
        "+ 145s  alert SampleAppCanaryAborted is firing\n"
    )
    table = summarize_runs.summarise(tmp_path)
    assert "| Alert pending | 1 | 116 | 116-116 |" in table
    assert "| Alert firing | 1 | 145 | 145-145 |" in table

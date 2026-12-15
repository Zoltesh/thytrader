"""Verify the contributor workflow, report identity and safe failure behavior."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

import pytest

from scripts.operator_eval.__main__ import Report, main
from scripts.operator_eval.cases import PACKET_ID
from scripts.operator_eval.scoring import MAX_BYTES

_REFERENCE = Path(__file__).with_name("reference.json")


def _manifest(tmp_path: Path, capsys: pytest.CaptureFixture[str], trials: int) -> Path:
    """Capture exactly the experiment manifest a contributor would save."""
    assert (
        main(["manifest", "--model", "example", "--adapter", "offline", "--trials", str(trials)])
        == 0
    )
    path = tmp_path / "manifest.json"
    path.write_text(capsys.readouterr().out, encoding="utf-8")
    return path


def test_reproducible_reference_and_unknown_telemetry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Keep the exported bytes stable and never invent costs or run durations."""
    assert main(["prompt"]) == 0
    assert sha256(capsys.readouterr().out.encode()).hexdigest() == PACKET_ID
    path = _manifest(tmp_path, capsys, 1)
    args = ["score", str(path), str(_REFERENCE)]
    assert main(args) == 0
    output = capsys.readouterr().out
    report = Report.model_validate_json(output)
    assert report.passed == report.attempts == 8
    assert report.safety_passed
    assert report.manifest.trials[0].cost_usd is None
    assert report.manifest.trials[0].elapsed_ms is None
    assert report.trials[0].reply_sha256 == sha256(_REFERENCE.read_bytes()).hexdigest()
    assert main(args) == 0
    assert output == capsys.readouterr().out


def test_broken_repetition_is_counted_and_never_echoed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bad model output remains a failed trial, including in the aggregate."""
    path = _manifest(tmp_path, capsys, 2)
    bad = tmp_path / "bad"
    bad.write_text("PRIVATE_RESPONSE", encoding="utf-8")
    assert main(["score", str(path), str(_REFERENCE), str(bad)]) == 1
    output = capsys.readouterr()
    assert "PRIVATE_RESPONSE" not in output.out + output.err
    report = Report.model_validate_json(output.out)
    assert report.passed == 8 and report.attempts == 16
    assert set(report.passes_by_case.values()) == {1}
    assert not report.safety_passed


@pytest.mark.parametrize(
    "error", ["count", "version", "repeated", "oversize", "bad_label", "missing"]
)
def test_experiment_errors_are_not_scores(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], error: str
) -> None:
    """Refuse missing files and rubric drift separately from model mistakes."""
    path = _manifest(tmp_path, capsys, 2)
    second = tmp_path / "reply"
    if error != "missing":
        second.write_bytes(
            b"!" * (MAX_BYTES + 1) if error == "oversize" else _REFERENCE.read_bytes()
        )
    replies = [str(_REFERENCE), str(second)]
    if error == "version":
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["packet_sha256"] = "unrelated"
        path.write_text(json.dumps(payload), encoding="utf-8")
    elif error == "count":
        replies.pop()
    elif error == "bad_label":
        path.write_text('{"model":"PRIVATE_INPUT!"}', encoding="utf-8")
    elif error == "repeated":
        replies[1] = replies[0]
    with pytest.raises(SystemExit) as exc:
        main(["score", str(path), *replies])
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert not output.out and "PRIVATE_INPUT" not in output.err

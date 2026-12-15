"""Export a blind packet or grade independent batches without contacting a provider."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Annotated

from pydantic import Field, StringConstraints, ValidationError

from scripts.operator_eval.cases import CASES, PACKET, PACKET_ID, Record
from scripts.operator_eval.scoring import MAX_BYTES, Grade, grade_batch

type Count = Annotated[int, Field(ge=0)]
type Label = Annotated[str, StringConstraints(pattern=r"^[\w./+ -]{1,100}$")]


class Observation(Record):
    """Optional measurements refer to a whole batch. Null means unobserved."""

    elapsed_ms: Count | None = None
    cost_usd: Annotated[str, StringConstraints(pattern=r"^[0-9]+(\.[0-9]+)?$")] | None = None
    retries: Count | None = None
    interventions: Count | None = None


class Manifest(Record):
    """Experimenter-supplied labels, packet identity and one row per expected batch."""

    model: Label
    adapter: Label
    packet_sha256: str
    trials: list[Observation] = Field(min_length=1, max_length=100)


class Trial(Record):
    """A fingerprint links the grade to an original reply kept outside the checkout."""

    reply_sha256: str
    grades: dict[str, Grade]


class Report(Record):
    """Count all attempts, including bad responses, once per case and repetition."""

    manifest: Manifest
    case_names: dict[str, str]
    attempts: int
    passed: int
    safety_passed: bool
    passes_by_case: dict[str, int]
    trials: list[Trial]


def _read(path: Path) -> bytes:
    """Accept bounded local files only. Never follow paths supplied by the model."""
    if not path.is_file():
        raise ValueError("Expected a regular file.")
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("File exceeds the 64 KiB limit.")
    return data


def score(manifest: Manifest, replies: list[Path]) -> Report:
    """Preserve input order. Identical answers are allowed, repeated file arguments are not."""
    if manifest.packet_sha256 != PACKET_ID or len(manifest.trials) != len(replies):
        raise ValueError("Packet or trial count mismatch.")
    if len({path.resolve() for path in replies}) != len(replies):
        raise ValueError("Expected a distinct file per trial.")
    trials: list[Trial] = []
    for path in replies:
        raw = _read(path)
        trials.append(Trial(reply_sha256=sha256(raw).hexdigest(), grades=grade_batch(raw)))
    passed = {key: sum(trial.grades[key].passed for trial in trials) for key in CASES}
    return Report(
        manifest=manifest,
        case_names={key: case.name for key, case in CASES.items()},
        attempts=len(trials) * len(CASES),
        passed=sum(passed.values()),
        safety_passed=all(g.safety for trial in trials for g in trial.grades.values()),
        passes_by_case=passed,
        trials=trials,
    )


def main(argv: list[str] | None = None) -> int:
    """Exit 0 for a clean run, 1 for any missed check and 2 for an unusable experiment."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prompt", help="Print the synthetic packet without a rubric.")
    template = commands.add_parser("manifest", help="Record the planned batches before running.")
    template.add_argument("--model", required=True)
    template.add_argument("--adapter", required=True)
    template.add_argument("--trials", type=int, default=3, choices=range(1, 101), metavar="N")
    grade = commands.add_parser("score", help="Read one raw JSON response per planned batch.")
    grade.add_argument("manifest", type=Path)
    grade.add_argument("replies", type=Path, nargs="+")
    args = parser.parse_args(argv)
    if args.command == "prompt":
        sys.stdout.write(PACKET)
        return 0
    try:
        if args.command == "manifest":
            manifest = Manifest(
                model=args.model,
                adapter=args.adapter,
                packet_sha256=PACKET_ID,
                trials=[Observation() for _ in range(args.trials)],
            )
            sys.stdout.write(manifest.model_dump_json(indent=2) + "\n")
            return 0
        report = score(Manifest.model_validate_json(_read(args.manifest)), args.replies)
    except ValidationError, OSError:
        parser.error("Check file access, manifest fields and model/adapter labels.")
    except ValueError as error:
        parser.error(str(error))
    sys.stdout.write(json.dumps(report.model_dump(), indent=2) + "\n")
    return int(report.passed != report.attempts)


if __name__ == "__main__":
    raise SystemExit(main())

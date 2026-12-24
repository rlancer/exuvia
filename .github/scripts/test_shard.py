"""The test files for one of N CI shards (ci.yml), printed one per line.

Usage:
    python .github/scripts/test_shard.py <shard> <of>                 # shard counts from 1
    python .github/scripts/test_shard.py --postgres                   # files that use a database server (SERVER_ENVS)
    python .github/scripts/test_shard.py --no-postgres <shard> <of>   # all other files, sharded

Files are weighed by the seconds their tests took (test_times.json, beside
this file), the heaviest first, each going to the lightest shard so far, so
the shards come out about even. A file the timings don't name yet weighs
SECONDS_A_TEST for each test it defines (``def test_``). The same files
always land in the same shard, and every test file lands in exactly one:
together the shards (and ``--postgres`` when split) are the whole suite.

To refresh the timings (when a shard has grown much slower than the others):

    uv run --with pytest-xdist pytest -q -n 4 --durations=0 --durations-min=0 > durations.txt
    python .github/scripts/test_shard.py --times durations.txt
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

TESTS = Path(__file__).resolve().parents[2] / "tests"
TIMES = Path(__file__).with_name("test_times.json")
SECONDS_A_TEST = 0.7
SERVER_ENVS = ("EXUVIA_TEST_POSTGRES_URL", "EXUVIA_TEST_CLICKHOUSE_URL")


def uses_postgres(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    return any(env in text for env in SERVER_ENVS)


def shards(n: int, files: list[Path] | None = None) -> list[list[str]]:
    if files is None:
        files = sorted(TESTS.glob("test_*.py"))
    times = json.loads(TIMES.read_text(encoding="utf-8")) if TIMES.exists() else {}

    def weight(f: Path) -> float:
        if f.name in times:
            return float(times[f.name])
        tests = len(re.findall(r"^\s*(?:async\s+)?def test_", f.read_text(encoding="utf-8"), re.M))
        return SECONDS_A_TEST * max(1, tests)

    weights = {f: weight(f) for f in files}
    out: list[list[str]] = [[] for _ in range(n)]
    load = [0.0] * n
    for f in sorted(files, key=lambda f: (-weights[f], f.name)):
        i = load.index(min(load))
        out[i].append(f"tests/{f.name}")
        load[i] += weights[f]
    return out


def write_times(durations: Path) -> None:
    """test_times.json from pytest's ``--durations=0`` report: seconds per file."""
    seconds: Counter[str] = Counter()
    for line in durations.read_text(encoding="utf-8").splitlines():
        m = re.match(r"([0-9.]+)s (?:call|setup|teardown)\s+tests/(test_\w+\.py)::", line)
        if m:
            seconds[m.group(2)] += float(m.group(1))
    TIMES.write_text(json.dumps({k: round(v, 1) for k, v in sorted(seconds.items())}, indent=1) + "\n", encoding="utf-8")
    print(f"{len(seconds)} files, {sum(seconds.values()):.0f}s in all")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--times"]:
        write_times(Path(args[1]))
        sys.exit(0)
    all_files = sorted(TESTS.glob("test_*.py"))
    if args == ["--postgres"]:
        print("\n".join(f"tests/{f.name}" for f in all_files if uses_postgres(f)))
        sys.exit(0)
    if args[:1] == ["--no-postgres"]:
        all_files = [f for f in all_files if not uses_postgres(f)]
        args = args[1:]
    shard, of = int(args[0]), int(args[1])
    if not 1 <= shard <= of:
        sys.exit(f"shard {shard} of {of}?")
    print("\n".join(sorted(shards(of, all_files)[shard - 1])))

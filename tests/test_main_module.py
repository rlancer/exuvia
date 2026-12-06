"""``python -m exuvia`` is the ``exuvia`` command."""

import subprocess
import sys


def exuvia(*args, cwd=None):
    return subprocess.run([sys.executable, "-m", "exuvia", *args], capture_output=True, text=True, cwd=cwd, timeout=120)


def test_python_m_exuvia_runs_the_command(tmp_path):
    version = exuvia("--version")
    assert version.returncode == 0 and version.stdout.startswith("exuvia "), version.stderr

    made = exuvia("init", str(tmp_path / "proj"))
    assert made.returncode == 0, made.stderr
    assert made.stdout.startswith("Initialized exuvia project at ")
    assert (tmp_path / "proj" / "nodes" / "hello.py").exists()

    # A usage error is the command's own, with its name.
    bad = exuvia("no-such-command")
    assert bad.returncode == 2 and bad.stderr.startswith("usage: exuvia ")

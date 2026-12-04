"""Run the same local quality gates used by continuous integration."""

import shlex
import shutil
import subprocess
import sys

COMMANDS = (
    ("ruff", "check", "."),
    ("ruff", "format", "--check", "."),
    ("mypy", "src/pantheon"),
    ("pytest",),
)


def main() -> int:
    """Run all checks with the locked uv environment, stopping on failure."""
    if shutil.which("uv") is None:
        print("uv is required to run the quality checks.", file=sys.stderr)
        return 1

    for command in COMMANDS:
        full_command = ["uv", "run", "--frozen", *command]
        print(f"+ {shlex.join(full_command)}", flush=True)
        result = subprocess.run(full_command, check=False)
        if result.returncode != 0:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

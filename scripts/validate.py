"""Local release gates. Does not initialize S3, use AWS credentials or apply plans."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def run(*cmd):
    print("+", *cmd, flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


if __name__ == "__main__":
    run(sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v")
    run(sys.executable, "tests/local.py")
    run("node", "--check", "app/static/dashboard.js")
    run("node", "--check", "app/static/capacity.js")
    run(sys.executable, "scripts/build.py")
    run("terraform", "fmt", "-check", "-recursive", "infra")
    for name in ["bootstrap","dev","prod"]:
        tf = ["terraform", f"-chdir=infra/{name}"]
        run(*tf, "init", "-input=false", "-backend=false", "-lockfile=readonly")
        run(*tf, "validate")
        if name != "bootstrap":
            run(*tf, "test")

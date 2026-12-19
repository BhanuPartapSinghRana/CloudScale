"""Review the destroy graph and require an explicit account-bound confirmation."""
import argparse
import subprocess
import tempfile
from pathlib import Path

from cloud import ROOT, deployment


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("environment", choices=["dev", "prod"])
    parser.add_argument("--destroy", action="store_true", help="Offer to execute the reviewed plan")
    args = parser.parse_args()
    config = deployment(args.environment)
    work = ROOT / "infra" / args.environment
    print(f"Review {config['account']} / {config['region']} / {config['environment']}", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        plan = Path(tmp) / "clean.tfplan"
        subprocess.run(["terraform", "plan", "-input=false", "-destroy", "-out", str(plan)],
                       check=True, cwd=work)
        if args.destroy:
            phrase = f"destroy {config['account']} {args.environment}"
            if input(f"Type '{phrase}' to permanently remove these resources\n") != phrase:
                raise SystemExit("Cancelled")
            subprocess.run(["terraform", "apply", str(plan)], check=True, cwd=work)


if __name__ == "__main__":
    main()

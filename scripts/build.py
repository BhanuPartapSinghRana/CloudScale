"""Build the same Linux x86_64 release on Windows, macOS or Linux."""
import hashlib
import ssl
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".build"
CA = "https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem"


def dependencies():
    OUT.mkdir(exist_ok=True)
    req = ROOT / "app/requirements.txt"
    vendor = OUT / hashlib.sha256(req.read_bytes()).hexdigest()[:16]
    if not vendor.exists():
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            target = Path(tmp) / "lib"
            subprocess.run([
                sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                "--only-binary=:all:", "--platform=manylinux2014_x86_64",
                "--implementation=cp", "--python-version=3.12", "--abi=cp312",
                "--no-compile", "--no-deps", "--target", str(target), "-r", str(req)
            ], check=True)
            with urllib.request.urlopen(CA, timeout=45) as response:
                cert = target / "rds.pem"
                cert.write_bytes(response.read())
                ssl.create_default_context(cafile=str(cert))
            target.rename(vendor)
    return vendor


def package():
    vendor = dependencies()
    files = {p.relative_to(vendor).as_posix(): p for p in vendor.rglob("*")
             if p.is_file() and p.relative_to(vendor).parts[0] not in {"bin", "Scripts"}
             and p.name not in {"RECORD", "direct_url.json"}}
    for name in ["server.py", "storage.py", "migrate.py", "schema.sql", "sqlite_rollup.sql", "index.html",
                 "static/dashboard.js", "static/style.css", "static/logo.svg"]:
        files[name] = ROOT / "app" / name
    dest = OUT / "release.zip"
    with zipfile.ZipFile(dest, "w") as archive:
        for name, source in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            content = source.read_bytes()
            if source.is_relative_to(ROOT / "app"):
                content = content.replace(b"\r\n", b"\n")
            archive.writestr(info, content, zipfile.ZIP_DEFLATED)
    print(dest, hashlib.sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    package()

"""Build a pinned standalone macOS x-cli with an HTTP guard. Never invoke collection."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

COMMIT = "ff9aa9e77c415b724c115a0ee8f7a978784c9b68"
# Apply only these reviewed parser files to a disposable, pinned checkout.
PARSER = {
    "errors.go": "c977a0a11e681c3d822d1e8859e5ba9cd7a6a8629049b98b377eee48c55d8ee3",
    "resolve.go": "f74f5d960dfff4da792f8909883faa6ad6667cad436a5ffaa445bd0fd6f24099",
    "syndication.go": "7a34f69360b1143d69b8a193bc14aeb619a8af83ac8b7e92c6a20ada1f41f023",
    "webpage.go": "a60cf60e08b420b9abf4a5382c7d741da0446d40d58cf3f4aac154f544494364",
    "profile_lookup_test.go": "3f19cf284e4c1f4caf0a254a31edcdbac3083b4a4b1ccd0c6ffb3241d176dc87",
}
GUARD = Path(__file__).resolve().parent / "xcli"
UPSTREAM = "https://github.com/tamnd/x-cli.git"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, help="Optional existing local x-cli git checkout")
    parser.add_argument(
        "--dest", type=Path, default=Path.home() / ".local/opt/targetforge-xcli-0.5.0-guard2"
    )
    parser.add_argument(
        "--parser-source",
        type=Path,
        default=Path.home() / "Desktop/x-cli-main",
        help="Reviewed external x-cli source root containing x/*.go",
    )
    args = parser.parse_args()
    dest = args.dest.resolve()
    if dest.is_relative_to(GUARD.parents[1]) or dest.exists():
        raise SystemExit("Choose a new destination outside TargetForge.")
    if platform.system() != "Darwin":
        raise SystemExit("This procedure targets macOS.")
    env = dict(
        os.environ,
        GOWORK="off",
        GOTOOLCHAIN="local",
        CGO_ENABLED="0",
        GOFLAGS="",
        GOENV="off",
        GOOS="darwin",
        GOARCH={"arm64": "arm64", "x86_64": "amd64"}[platform.machine()],
        GOARM64="v8.0",
        GOAMD64="v1",
        GIT_NO_REPLACE_OBJECTS="1",
    )
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        src = root / "upstream"

        def run(*cmd, cwd=root):
            return subprocess.check_output(cmd, cwd=cwd, env=env, text=True).strip()

        if run("go", "env", "GOVERSION") != "go1.27.5":
            raise SystemExit("Use Go 1.27.5 for the reproducible macOS build.")
        run(
            "git",
            "clone",
            "--quiet",
            "--no-local",
            "--depth=1",
            "--branch",
            "v0.5.0",
            "--",
            str(args.checkout.resolve()) if args.checkout else UPSTREAM,
            str(src),
        )
        if run("git", "rev-parse", "HEAD", cwd=src) != COMMIT or run(
            "git", "status", "--porcelain", cwd=src
        ):
            raise SystemExit("Unexpected x-cli source.")
        for name, expected in PARSER.items():
            data = (args.parser_source / "x" / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != expected:
                raise SystemExit(f"Unreviewed parser input: {name}")
            (src / "x" / name).write_bytes(data)
        run("go", "test", "-count=1", "./x", "-run", "^TestPublicProfile", cwd=src)
        run("go", "test", str(GUARD / "guard.go"), str(GUARD / "guard_test.go"), cwd=src)
        overlay = root / "overlay.json"
        overlay.write_text(
            json.dumps({"Replace": {str(src / "cmd/x/tfguard.go"): str(GUARD / "guard.go")}})
        )
        binary = root / "x"
        run(
            "go",
            "build",
            "-overlay",
            str(overlay),
            "-trimpath",
            "-mod=readonly",
            "-buildvcs=false",
            "-ldflags=-s -w -X github.com/tamnd/x-cli/cli.Version=0.5.0-guard2",
            "-o",
            str(binary),
            "./cmd/x",
            cwd=src,
        )
        data = binary.read_bytes()
        if b"TargetForge-x-cli/0.5.0-guard2" not in data:
            raise SystemExit("Guard missing in binary.")
        dest.mkdir(mode=0o700, parents=True)
        for name in ("LICENSE", "NOTICE"):
            shutil.copyfile(src / name, dest / name)
        shutil.copyfile(GUARD / "guard.go", dest / "guard.go")
        # Keep exact external inputs for rebuilding even if the Desktop checkout changes.
        (dest / "x-src" / "x").mkdir(parents=True)
        for name in PARSER:
            shutil.copyfile(src / "x" / name, dest / "x-src" / "x" / name)
        shutil.copyfile(binary, dest / "x")
        (dest / "x").chmod(0o500)
        print("SHA-256", hashlib.sha256(data).hexdigest())
        print("TARGETFORGE_XCLI_BIN", dest / "x")


if __name__ == "__main__":
    main()

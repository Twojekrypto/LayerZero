"""Check tracked or staged data without logging matched values. Build a minimal Pages site."""
import argparse
import os
import re
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_FILES = ("index.html", "style.css", "app.js", "logo-layerzero.png", "lz-icon.svg", "zro_data.json")
PRIVATE_NAME = re.compile(
    r"(?i)(?:^|/)(?:\.env(?:\..*)?|\.mempalace-brain\.yaml|\.netrc|\.npmrc|id_(?:rsa|ed25519|ecdsa)|"
    r"(?:credentials|secrets?)(?:\..*)?|.*\.(?:pem|p12|pfx|key|keystore|log))$"
)
PATTERNS = {
    "Etherscan key": rb"\b[A-Z0-9]{34}\b",
    "credential URL": rb"(?i)(?:[?&](?:api[_-]?key|token|key|secret|access_token)=|alchemy(?:api\.io|\.com)/v2/|infura\.io/v3/|discord(?:app)?\.com/api(?:/v\d+)?/webhooks/\d+/|https?://[^/\s:]+:[^/\s@]+@)[\w.-]{10,}",
    "literal credential": rb"""(?i)(?:api[_-]?key|password|webhook(?:_url)?|secret|private_key|seed_phrase|mnemonic|access_token)["']?\s*[:=]\s*["']?(?!os\.environ\.get\()[\w/+.-]{14,}""",
    "token": rb"\b(?:github_pat_[\w]{40,}|gh[pousr]_[\w]{30,}|sk-[\w-]{28,}|xox[baprs]-[\w-]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b",
    "private key": rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    "local path": rb"(?i)(?:/Users/|/home/|[A-Z]:\\Users\\)[\w.-]+",
    "personal email": rb"(?i)\b[\w.+-]{1,64}@(?!users\.noreply\.github\.com\b)[\w.-]+\.[a-z]{2,}\b",
}
CHECKS = [(name, re.compile(pattern)) for name, pattern in PATTERNS.items()]


def check_file(name, content):
    if PRIVATE_NAME.search(name):
        return "private file type"
    # Do not mistake compressed image or PDF bytes for text.
    if name.endswith((".png", ".pdf")) and content.startswith((b"\x89PNG\r\n\x1a\n", b"%PDF-")):
        return None
    for reason, pattern in CHECKS:
        match = pattern.search(content)
        if match:
            line = content.count(b"\n", 0, match.start()) + 1
            return f"{reason} at line {line}"
    return None


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def check_repository(staged=False):
    if staged:
        for field in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
            if not re.search(rb"<[^>]+@users\.noreply\.github\.com>", git("var", field)):
                raise SystemExit("Use your GitHub noreply address for public commits.")
        files = git("diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z")
    else:
        files = git("ls-files", "-z")
    errors = 0
    for raw in files.split(b"\0"):
        if not raw:
            continue
        name = os.fsdecode(raw)
        path = ROOT / name
        if not staged and path.is_symlink():
            reason = "unexpected symlink"
        else:
            # Inspect the index, not an unstaged edit that could hide a staged secret.
            reason = check_file(name, git("show", ":" + name) if staged else path.read_bytes())
        if reason:
            safe_name = "file" if check_file("", raw) else ascii(name)
            print(f"Blocked {safe_name}: {reason}")
            errors += 1
    if errors:
        raise SystemExit(f"Privacy check failed for {errors} file(s).")
    print("Publication privacy checks passed.")


def build_pages(target):
    # Never reuse a directory that could contain stale or unrelated files.
    target.mkdir()
    for name in PUBLIC_FILES:
        path = ROOT / name
        if path.is_symlink() or not path.is_file():
            raise SystemExit(f"Missing regular file: {name}")
        data = path.read_bytes()
        if check_file(name, data):
            raise SystemExit(f"Blocked publishing {name}.")
        (target / name).write_bytes(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--pages", type=Path)
    args = parser.parse_args()
    check_repository(args.staged)
    if args.pages:
        build_pages(args.pages)

"""Verify the writer's starting revision even if GitHub is temporarily unavailable."""
import subprocess
import time


def remote_head():
    for attempt in range(3):
        try:
            output = subprocess.check_output(
                ["git", "ls-remote", "--exit-code", "origin", "refs/heads/master"],
                timeout=30, stderr=subprocess.DEVNULL, text=True,
            )
            sha, ref = output.strip().split("\t")
            if ref == "refs/heads/master" and sha:
                return sha
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
            pass
        if attempt < 2:
            time.sleep(2 ** (attempt + 1))
    raise SystemExit("Cannot verify remote master after 3 attempts; refusing to publish.")


if __name__ == "__main__":
    print(remote_head())

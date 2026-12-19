#!/usr/bin/env python3
"""
Shared utilities for ZRO Dashboard scripts.
- Atomic JSON writes (crash-safe)
- Common HTTP fetch with retry
- Etherscan API key management with automatic fallback
"""
import json, os, re, tempfile, time
from urllib.request import urlopen, Request


def atomic_json_dump(data, path, indent=2):
    """Write JSON atomically: write to .tmp then rename.
    If process crashes mid-write, the original file stays intact."""
    path = os.fspath(path)
    dir_path = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-json-", suffix=".json", dir=dir_path)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


# --- Etherscan API key fallback ---
_api_keys = []
_current_key_idx = 0
_rejected_keys = set()
_validation_blocked = False


def get_api_key():
    """Get current Etherscan API key with automatic fallback."""
    global _api_keys, _current_key_idx
    if not _api_keys:
        keys = [os.getenv(name, "").strip() for name in ("ETHERSCAN_API_KEY", "ETHERSCAN_API_KEY_2")]
        if os.getenv("ETHERSCAN_PREFERRED_KEY") == "2":
            keys.reverse()
        _api_keys = [key for key in dict.fromkeys(keys) if key and key not in _rejected_keys]
    if not _api_keys:
        return ""
    return _api_keys[_current_key_idx % len(_api_keys)]


def switch_api_key():
    """Switch to the next available API key."""
    global _current_key_idx
    if len(_api_keys) > 1:
        _current_key_idx += 1
        print(f"  🔄 Switched to API key #{(_current_key_idx % len(_api_keys)) + 1}")
        return True
    return False


def fetch_json(url, retries=3, delay=2):
    """Fetch JSON from URL with retry logic + API key fallback."""
    global _validation_blocked
    etherscan = url.startswith("https://api.etherscan.io/v2/api?") and "apikey=" in url
    if etherscan and _validation_blocked:
        return None
    for attempt in range(retries):
        # Scanners build URLs with a module-level key, even after a previous rejection.
        if etherscan:
            key = get_api_key()
            if not key and _rejected_keys:
                return None
            if key:
                url = re.sub(r'([?&]apikey=)[^&]*', lambda match: match[1] + key, url)
        try:
            req = Request(url, headers={"User-Agent": "ZRO-Dashboard/1.0"})
            with urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())
                if etherscan and key and isinstance(data, dict) and data.get("status") == "0":
                    reason = str(data.get("result", "")).lower()
                    if "too many invalid api key attempts" in reason:
                        _validation_blocked = True
                        print("::warning::Etherscan temporarily blocked key validation; keeping previous data.")
                        return None
                    if "invalid api key" in reason:
                        _rejected_keys.add(key)
                        _api_keys.remove(key)
                        print("::warning::Etherscan rejected an API key. Check repository secrets.")
                        if get_api_key() and attempt < retries - 1:
                            continue
                        return data
                if isinstance(data, dict) and "rate limit" in str(data.get("result", "")).lower():
                    if etherscan:
                        switch_api_key()
                    if attempt < retries - 1:
                        time.sleep(delay * (2 ** attempt))
                        continue
                    return None
                return data
        except Exception as e:
            if attempt < retries - 1:
                print(f"  ⚠️ Attempt {attempt+1} failed: {type(e).__name__}")
                time.sleep(delay)
    return None

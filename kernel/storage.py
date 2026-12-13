"""Small JSON state files, safe to share between the daemon and the MCP server."""
import contextlib
import fcntl
import json
import os

STATE_DIR = os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "kernel")


@contextlib.contextmanager
def locked_json(name: str, default):
    """Yield the file's contents under a lock; changes made to them are saved.

    A file that can't be parsed raises, so it is never overwritten.
    """
    os.makedirs(STATE_DIR, exist_ok=True)
    path = os.path.join(STATE_DIR, name)
    with open(f"{path}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(path) as f:
                before = f.read()
            data = json.loads(before)
        except FileNotFoundError:
            before, data = None, default
        yield data
        after = json.dumps(data, indent=2)
        if after != before:
            tmp = f"{path}.tmp"
            with open(tmp, "w") as f:
                f.write(after)
            os.replace(tmp, path)

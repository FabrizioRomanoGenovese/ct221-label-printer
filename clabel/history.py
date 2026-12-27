"""Recently printed labels, shared by the app and the MCP server."""
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path

KEEP = 50


def path():
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(base) / "clabel" / "recent.json"


def load():
    """Newest first. A missing or damaged file counts as empty."""
    try:
        return json.loads(path().read_text())
    except (OSError, ValueError):
        return []


def add(label, rows, copies, number):
    """Remember a print. Printing the same thing again moves it to the top."""
    key = json.dumps([label, rows], sort_keys=True)
    entry = {"id": hashlib.sha1(key.encode()).hexdigest()[:8],
             "printed": datetime.datetime.now().isoformat(" ", "minutes"),
             "label": label, "rows": rows, "copies": copies, "number": number}
    target = path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            entries = [entry] + [e for e in load() if e["id"] != entry["id"]]
            new = target.with_suffix(".tmp")
            new.write_text(json.dumps(entries[:KEEP]))
            new.replace(target)
    except OSError:
        pass  # the labels are already printed; history is not worth failing for

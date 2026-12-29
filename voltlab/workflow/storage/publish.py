"""Stage a user-selected output beside its destination without exposing partial files."""

import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def staging(path):
    if path.exists():
        raise FileExistsError(path)
    # Same filesystem for atomic publication, own directory for SQLite sidecars.
    with TemporaryDirectory(dir=path.parent, prefix=".voltlab-") as tmp:
        yield Path(tmp) / ("draft" + path.suffix)


def publish(temp, destination):
    # Both operations fail atomically if another writer creates the name while we save.
    if os.name == "nt":
        temp.rename(destination)
    else:
        os.link(temp, destination)

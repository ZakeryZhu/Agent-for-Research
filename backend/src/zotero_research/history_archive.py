"""Read restored evidence from its immutable corpus, never from a newer index."""

from contextlib import contextmanager
from copy import copy
from dataclasses import replace
from pathlib import Path
import re
import sqlite3

from thesis_rag.metadata import MetadataStore


class ArchivedMetadata(MetadataStore):
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        # Do not run schema recovery, rebuild vectors or mutate the old corpus.
        conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()


def archived_rag(base, directory, scope):
    name = scope.get("_restored_corpus")
    if name is None:
        return base
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,80}", name):
        raise ValueError("Invalid restored history archive")
    root = (Path(directory) / "history-archives").resolve()
    archive = root / name
    database = archive / "metadata.sqlite3"
    if not database.resolve().is_relative_to(root) or not database.is_file():
        # A missing archive must not silently substitute different current text.
        raise ValueError("Restored history evidence is unavailable")
    result = copy(base)
    result.config = replace(base.config, data_dir=archive, sqlite_path=database)
    result.metadata = ArchivedMetadata(database)
    return result

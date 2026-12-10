"""Module `folders`: the folders Bothy Files serves, chosen by an admin.

One non-secret value, `folders.list`: the whole list of source records
(bothy_common/sources.py), so a write is one versioned, audited change and two
admins cannot half-merge their edits (`if_version`, as every setting).

Only an INSTALLED box has it (the `folders` module of stack/modes.yml sets
SOURCES_OUT); the dev box's roots stay in apps/bothy-files/policy.toml.

The list is rendered to SOURCES_OUT, which bothy-files re-reads when it changes
and the host's collector reads for project scanning. The file only names
folders: what may be served from them is decided by the reader, against its
mounts (safepath), so a bad record here can narrow what is served, never widen it.

A write is gated three ways: the edge's admin gate on the route, the lock switch
`files/folders` (starts locked, like Bothy's own environment), and the record
rules. The generic value routes refuse this module (server.py), so an operator
cannot write the list.

Seeding: `bothy migrate` writes SOURCES_SEED, the checkout box's roots. It is
imported only while the list has NEVER been set, so it can never undo an admin.
"""

from __future__ import annotations

import os
import sys
import tempfile

from bothy_common import sources

from . import errors as E
from . import locks

MODULE = "folders"
KEY = "list"
LOCK = ("files", "folders")


def log(msg: str) -> None:
    sys.stderr.write(f"bothy-settings: folders: {msg}\n")
    sys.stderr.flush()


def register(store, *, actor: str = "system:bootstrap") -> None:
    store.register_fields(MODULE, {KEY: False}, actor=actor, surface="bootstrap")
    store.register_fields(locks.MODULE, {c.key: False for c in locks.OPTIONAL}, actor=actor,
                          surface="bootstrap")


def read(store) -> tuple[int, list[dict]]:
    """(version, sources). A stored value that no longer validates reads as no
    sources at all - fail closed - while keeping its version, so it can be replaced."""
    m = store.get_meta(MODULE, KEY)
    if not m.set:
        return 0, []
    try:
        return m.version, sources.records(m.value, strict=False)
    except sources.SourceError as e:
        log(f"the stored list is refused: {e}")
        return m.version, []


def _write(store, recs: list[dict], *, actor: str, surface: str, if_version: int) -> None:
    store.put_value(MODULE, KEY, recs, actor=actor, surface=surface, if_version=if_version)


def check_unlocked(store) -> None:
    if not locks.is_unlocked(store, *LOCK):
        raise PermissionError(f"locked: '{locks.find(*LOCK).label}' is locked in Settings > Locks")


def put(store, doc: object, was: object, *, actor: str, surface: str, if_version: int) -> None:
    """Add a source, or replace the one named `was` (default: its own name)."""
    check_unlocked(store)
    try:
        new = sources.record(doc)
        _, cur = read(store)
        old = new["name"] if was is None else was
        if was is not None and not any(r["name"] == was for r in cur):
            raise sources.SourceError("there is no source of that name to change")
        if new["name"] != old and any(r["name"] == new["name"] for r in cur):
            raise sources.SourceError("there is already a source of that name")
        recs = sources.records([r for r in cur if r["name"] != old] + [new], strict=False)
    except sources.SourceError as e:
        raise E.ValidationError(str(e)) from None
    _write(store, recs, actor=actor, surface=surface, if_version=if_version)


def delete(store, name: object, *, actor: str, surface: str, if_version: int) -> None:
    check_unlocked(store)
    _, cur = read(store)
    if not any(r["name"] == name for r in cur):
        raise E.NotFound("there is no source of that name")
    _write(store, [r for r in cur if r["name"] != name], actor=actor, surface=surface,
           if_version=if_version)


def seed(store, path: str) -> bool:
    """Import `bothy migrate`'s list while the setting has never been written."""
    if not path or store.get_meta(MODULE, KEY).set:
        return False
    try:
        with open(path, encoding="utf-8") as fh:
            recs = sources.loads(fh.read(1_000_000))
    except FileNotFoundError:
        return False
    except (OSError, UnicodeDecodeError, sources.SourceError) as e:
        log(f"the seed file is refused: {e}")
        return False
    _write(store, recs, actor="system:migrate", surface="import", if_version=0)
    log(f"seeded {len(recs)} folder(s) from the migration")
    return True


def render(store, out: str) -> str | None:
    """Write the list for the readers, atomically. Returns why it failed, or
    None. A failure leaves the previous file, and says so in the page."""
    try:
        _, recs = read(store)
        d = os.path.dirname(out)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".sources.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(sources.dumps(recs))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, out)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    except (OSError, E.SettingsError, sources.SourceError) as e:
        log(f"not written to {out}: {type(e).__name__}")
        return "the list was saved but could not be handed to Files; see the service log"
    return None

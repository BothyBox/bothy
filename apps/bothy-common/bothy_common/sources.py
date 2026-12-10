"""Admin-managed folder sources: the record, and the rules that need no filesystem.

A SOURCE is a folder an admin chose for Bothy Files to show (Settings > Folders).
Three programs read the same record, so the shape and the refusals are here once:

  * bothy-settings validates and stores it, then renders it to sources.json;
  * bothy-files serves it (safepath adds the checks that need the filesystem:
    symlinks, the editable area, the folders that are never served);
  * the collector scans the ones that say so for project.dev.yml.

    {"name": "stacks", "path": "projects/BothyBox/bothy",
     "capabilities": {"write": true, "projects": false}}

`path` is relative to the BASE, the one host folder mounted when the box was
installed; "" is the base itself. `capabilities` is a map so a new one can be
added without a new record shape: a writer refuses a capability it does not know,
and a reader never grants one.

Standard library only. FAIL CLOSED: anything that is not exactly right is a
SourceError, and a reader that meets one serves nothing from that file.
"""

from __future__ import annotations

import json
import re

SCHEMA = 1
NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
# `notes` is the install's own root (its policy file declares it); a source may
# not take its place.
RESERVED_NAMES = frozenset({"notes"})
CAPABILITIES = ("write", "projects")
MAX_SOURCES = 32
MAX_PATH = 512
# The `home` root's rules, applied to the base of EVERY source however it was
# added: every credential store in a home directory is a top-level dot entry, and
# `backups` holds plaintext copies of .env (apps/bothy-files/policy.toml).
DENY_TOP = frozenset({"backups"})
# Never a source, nor anywhere below one, at any depth.
DENY_PARTS = frozenset({".git", ".ssh", ".gnupg", "secrets"})
_BAD_CHARS = re.compile(r"[\x00-\x1f\x7f\\]")


class SourceError(ValueError):
    """A record that may not be stored or served. The message is safe to show."""


def clean_path(path: object) -> str:
    """A base-relative folder path in its one spelling, or SourceError."""
    if not isinstance(path, str):
        raise SourceError("path must be a string")
    if path == "":
        return ""
    if len(path) > MAX_PATH or _BAD_CHARS.search(path):
        raise SourceError("that path is too long or holds a control character")
    # A lone surrogate (JSON can carry one) is a name no filesystem call takes.
    # U+DC80..U+DCFF stay: they are how Python spells a non-UTF-8 byte of a
    # real folder's name.
    try:
        path.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        raise SourceError("that path is not a name a folder can have") from None
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise SourceError("the path must be relative, without `.`, `..` or empty parts")
    if hidden(parts):
        raise SourceError("that folder is never served: it holds credentials, backups "
                          "or a repository's own store")
    return path


def hidden(parts: list[str]) -> bool:
    """Is a base-relative path (split into parts) one that is never served?"""
    if not parts or parts == [""]:
        return False
    return (parts[0].startswith(".") or parts[0] in DENY_TOP
            or any(p in DENY_PARTS for p in parts))


def within(path: str, outer: str) -> bool:
    """`path` is `outer` or below it; both base-relative, "" is the base itself."""
    return outer == "" or path == outer or path.startswith(outer + "/")


def record(doc: object, *, strict: bool = True) -> dict:
    """One source, validated and normalised. `strict` (a writer) refuses an
    unknown field or capability; a reader drops them, so it never grants one."""
    if not isinstance(doc, dict):
        raise SourceError("a source is an object")
    if strict and set(doc) - {"name", "path", "capabilities"}:
        raise SourceError("a source is name, path and capabilities")
    name = doc.get("name")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise SourceError("the name is 1-32 of a-z, 0-9, `-` and `_`, starting with a letter")
    if name in RESERVED_NAMES:
        raise SourceError(f"`{name}` is the box's own root; choose another name")
    path = clean_path(doc.get("path"))
    caps = doc.get("capabilities", {})
    if not isinstance(caps, dict):
        raise SourceError("capabilities is an object")
    if strict and set(caps) - set(CAPABILITIES):
        raise SourceError("capabilities are " + ", ".join(CAPABILITIES))
    out = {}
    for c in CAPABILITIES:
        v = caps.get(c, False)
        if not isinstance(v, bool):
            raise SourceError(f"capability {c} is true or false")
        out[c] = v
    if out["write"] and path == "":
        raise SourceError("the whole base folder cannot be editable; choose a folder inside it")
    return {"name": name, "path": path, "capabilities": out}


def records(docs: object, *, strict: bool = True) -> list[dict]:
    """A whole list: every record valid, names unique, bounded."""
    if not isinstance(docs, list) or len(docs) > MAX_SOURCES:
        raise SourceError(f"at most {MAX_SOURCES} sources")
    out = [record(d, strict=strict) for d in docs]
    if len({r["name"] for r in out}) != len(out):
        raise SourceError("two sources have the same name")
    return sorted(out, key=lambda r: r["name"])


def dumps(docs: list[dict]) -> str:
    return json.dumps({"schema": SCHEMA, "sources": records(docs)}, indent=1, sort_keys=True) + "\n"


def loads(text: str) -> list[dict]:
    """The rendered file. Any fault refuses the WHOLE file."""
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        raise SourceError("not JSON") from None
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise SourceError("not a sources file this version reads")
    return records(doc.get("sources"), strict=False)

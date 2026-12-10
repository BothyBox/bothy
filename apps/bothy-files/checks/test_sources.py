#!/usr/bin/env python3
"""Admin-chosen folder sources (Settings > Folders): the boundary.

Run: <python with ruamel.yaml> checks/test_sources.py

The SHIPPED installed policy (stack/installed/bothy-files-folders.policy.toml),
with only its container paths rewritten to a temporary tree: a "home" with
secrets in the usual places, a BothyBox checkout, and symlinks out of it. Every
source below could have been typed by an admin; the cases assert what it can
never reach however it was added, and that a broken list serves nothing.
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import urllib.parse
from http.server import ThreadingHTTPServer

SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APPS = os.path.dirname(SVC)
REPO = os.path.dirname(APPS)
sys.path.insert(0, SVC)
sys.path.insert(0, os.path.join(APPS, "bothy-common"))

TMP = os.path.realpath(tempfile.mkdtemp(prefix="sources-"))
BASE = os.path.join(TMP, "base")


def put(rel: str, body: str = "x\n") -> None:
    p = os.path.join(BASE, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write(body)


SERVED = [
    "projects/app/src/a.txt", "projects/app/.env", "projects/app/.github/w.yml",
    "work/checkout/README.md", "work/checkout/stack/modes.yml",
    "work/checkout/apps/bothy-collector/placement.yml", "docs/n.md", "plain/.env",
]
NEVER = [
    ".ssh/id_ed25519", ".config/bothy/secrets/k", ".bashrc", ".local/share/x",
    "backups/env.bak", "projects/app/.git/config", "projects/app/secrets/t",
    "projects/app/.ssh/k", "install/stack/.env",
    "work/checkout/.env", "work/checkout/apps/bothy-ops/secrets/token",
    "work/checkout/apps/bothy-ops/audit/a.log", "work/checkout/monitoring/oci-auth.env",
    "work/checkout/monitoring/kube-auth/token", "work/checkout/backups/db.sql",
]
for rel in SERVED + NEVER:
    put(rel)
os.symlink("/etc", os.path.join(BASE, "projects/etc-link"))
os.symlink("../.ssh", os.path.join(BASE, "projects/ssh-link"))
os.symlink("../../.bashrc", os.path.join(BASE, "projects/app/rc-link"))
os.symlink(".ssh", os.path.join(BASE, "innocent"))
os.symlink("work/checkout", os.path.join(BASE, "alias"))
os.makedirs(os.path.join(TMP, "notes"))

policy = open(os.path.join(REPO, "stack/installed/bothy-files-folders.policy.toml"), encoding="utf-8").read()
for want, got in (('path = "/repos/notes"', os.path.join(TMP, "notes")),
                  ('path = "/repos/base"', BASE),
                  ('edit = "/repos/edit"', os.path.join(BASE, "projects")),
                  ('path = "/var/lib/bothy/trash"', os.path.join(TMP, "trash")),
                  ('path = "/var/lib/bothy/config-trash"', os.path.join(TMP, "config-trash"))):
    if want not in policy:
        sys.exit(f"checks/test_sources.py cannot find {want!r} in the installed folders policy")
    os.makedirs(got, exist_ok=True)
    policy = policy.replace(want, want.split(" = ")[0] + f' = "{got}"')
POLICY = os.path.join(TMP, "policy.toml")
with open(POLICY, "w", encoding="utf-8") as fh:
    fh.write(policy)
LIST = os.path.join(TMP, "sources.json")
os.environ.update({"POLICY_FILE": POLICY, "SOURCES_FILE": LIST,
                   "BOTHY_FILES_EDIT_REL": "projects", "BOTHY_FILES_FORBID": "base/install:mask-config",
                   "AUDIT_LOG": os.path.join(TMP, "audit", "w.log"),
                   "CONFIG_AUDIT_LOG": os.path.join(TMP, "audit", "p.log"), "PORT": "0"})

from bothy_common import safepath, sources  # noqa: E402
import app  # noqa: E402

bad = 0


def say(ok: bool, what: str, detail: str = "") -> None:
    global bad
    bad += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'}  {what}{'' if ok else '  ' + detail}")


def refused(root: str, rel: str, **kw) -> bool:
    try:
        safepath.resolve(root, rel, **kw)
    except safepath.PathRefused:
        return True
    return False


_n = 0


def listed(*recs: dict, raw: str | None = None) -> None:
    """Write the list as bothy-settings does (a new file each time) and reload."""
    global _n
    _n += 1
    tmp = f"{LIST}.{_n}"
    with open(tmp, "w") as fh:
        fh.write(raw if raw is not None else json.dumps({"schema": 1, "sources": list(recs)}))
    os.replace(tmp, LIST)
    safepath.refresh_sources()


def src(name: str, path: str, write: bool = False, projects: bool = False) -> dict:
    return {"name": name, "path": path, "capabilities": {"write": write, "projects": projects}}


# ── nothing listed, nothing served ──────────────────────────────────────────
safepath.refresh_sources()
say(sorted(safepath.ROOTS) == ["notes"], "with no list only the install's own notes root exists")
say(refused("home", "docs/n.md"), "...and an unlisted name is unknown")

# ── what a record may not be ────────────────────────────────────────────────
for p in (".ssh", ".config", ".config/bothy", "..", "../x", "/etc", "projects/..", "backups",
          "projects/app/.git", "projects/app/secrets", "a//b", "."):
    try:
        sources.record(src("s", p))
        say(False, f"a source at {p!r} is refused by the record rules")
    except sources.SourceError:
        say(True, f"a source at {p!r} is refused by the record rules")
for doc in (src("notes", "docs"), src("Up", "docs"), src("w", "", write=True),
            {**src("s", "docs"), "extra": 1}):
    try:
        sources.record(doc)
        say(False, f"record {doc['name']!r}/{doc['path']!r} refused")
    except sources.SourceError:
        say(True, f"record {doc['name']!r}/{doc['path']!r} refused")
for p, why in (("install", "the install root"), ("install/stack", "inside the install root"),
               ("innocent", "a symlink to .ssh"), ("alias", "a symlinked folder"),
               ("projects/etc-link", "a symlink to /etc"), ("nope", "a missing folder"),
               ("work/checkout/monitoring/kube-auth", "a checkout's live state"),
               ("work/checkout/backups", "a checkout's backups")):
    listed(src("s", p))
    say("s" not in safepath.ROOTS and not safepath.source_status()["s"]["ok"], f"{why} is not served as a source")

# ── the base itself: everything ordinary, nothing sensitive ─────────────────
listed(src("home", ""), src("proj", "projects", write=True, projects=True),
       src("stacks", "work/checkout"), src("docs", "docs", write=True))
for rel in SERVED:
    say(not refused("home", rel), f"home reads {rel}")
for rel in NEVER + ["innocent/id_ed25519", "projects/ssh-link/id_ed25519", "projects/app/rc-link",
                    "projects/etc-link/passwd", "alias/.env", "../notes/x", "/etc/passwd"]:
    say(refused("home", rel), f"home refuses {rel}")
for root, rel in (("proj", "app/.git/config"), ("proj", "app/secrets/t"), ("proj", "ssh-link/id_ed25519"),
                  ("proj", "app/rc-link"), ("proj", "../.bashrc"), ("stacks", ".env"),
                  ("stacks", "monitoring/oci-auth.env"), ("stacks", "apps/bothy-ops/audit/a.log")):
    say(refused(root, rel), f"{root} refuses {rel}")
    say(refused(root, rel, for_write=True), f"{root} refuses writing {rel}")

# ── writes ──────────────────────────────────────────────────────────────────
say("proj" in safepath.WRITABLE_ROOTS and not refused("proj", "app/src/a.txt", for_write=True),
    "an editable folder inside the edit area takes a write")
say(safepath.resolve("proj", "app/src/a.txt", for_write=True).abspath.startswith(os.path.join(BASE, "projects")),
    "...through the edit mount")
say("docs" not in safepath.WRITABLE_ROOTS and refused("docs", "n.md", for_write=True)
    and "read-only" in safepath.source_status()["docs"]["note"],
    "asked-for write outside the edit area is read-only, and says why")
say(refused("home", "projects/app/src/a.txt", for_write=True), "the read-only home takes no write, even there")
say("home" in safepath.ALIAS_ROOTS, "the base is an alias when other folders exist (search says it once)")
say("home" not in app.searchable_roots(), "...and is skipped by search-all")

# ── listings and archives obey the same rules ───────────────────────────────
top = {e.res.relpath for e in safepath.list_dir("home", "")[1]}
say(not top & {".ssh", ".config", ".bashrc", "backups", ".local"} and "projects" in top,
    "the base listing shows no dot entry and no backups", str(top))
members = {m.res.relpath for m in safepath.collect("home", "")[0]}
say(not members & set(NEVER), "an archive of the base carries nothing refused", str(members & set(NEVER)))
say("work/checkout/README.md" in members, "...and does carry what is served")

# ── the browse that feeds the picker ────────────────────────────────────────
names = [f["name"] for f in app.browse("")["folders"]]
say(names == ["docs", "plain", "projects", "work"], "the picker lists ordinary directories only", str(names))
say([f["editable"] for f in app.browse("")["folders"] if f["name"] == "projects"] == [True]
    and app.browse("")["editable"] is False, "editable is said per folder, never for the base")
for p in (".ssh", "innocent", "alias", "install", "..", "projects/etc-link"):
    try:
        app.browse(p)
        say(False, f"browsing {p} is refused")
    except (safepath.PathRefused, sources.SourceError):
        say(True, f"browsing {p} is refused")

# ── a checkout's markers cannot be removed from a browser ───────────────────
listed(src("proj", "projects", write=True))
put("projects/co/stack/modes.yml")
put("projects/co/.env")
say(safepath.delete_refusal(safepath.resolve("proj", "co/stack/modes.yml", for_write=True)) is not None,
    "deleting a checkout's marker is refused")
say(refused("proj", "co/.env"), "...so its .env stays refused")
say(safepath.delete_refusal(safepath.resolve("proj", "app/src/a.txt", for_write=True)) is None,
    "an ordinary file may be deleted")

# ── the config forms patch only an editable `stacks` ────────────────────────
listed(src("stacks", "work/checkout"))
say("stacks" not in safepath.CONFIG_ROOTS, "a read-only stacks folder is not a config root")
os.makedirs(os.path.join(BASE, "projects/co/apps"), exist_ok=True)
listed(src("stacks", "projects/co", write=True))
say("stacks" in safepath.CONFIG_ROOTS, "an editable stacks folder is")

# ── changes without a restart ───────────────────────────────────────────────
listed(src("docs", "docs"))
say("stacks" not in safepath.ROOTS and refused("stacks", "stack/modes.yml"), "a removed source is unknown at once")
os.rename(os.path.join(BASE, "docs"), os.path.join(BASE, "docs.old"))
os.symlink(".ssh", os.path.join(BASE, "docs"))
say(refused("docs", "id_ed25519"), "a source swapped for a symlink after loading is not served")
os.unlink(os.path.join(BASE, "docs"))
os.rename(os.path.join(BASE, "docs.old"), os.path.join(BASE, "docs"))

# ── a broken list serves nothing ────────────────────────────────────────────
for raw, what in (("{", "unparseable"), ('{"schema": 2, "sources": []}', "another schema"),
                  (json.dumps({"schema": 1, "sources": [src("docs", "docs"), src("s", ".ssh")]}),
                   "one bad record beside a good one"),
                  (json.dumps({"schema": 1, "sources": [src("a", "docs"), src("a", "plain")]}), "a duplicate name")):
    listed(src("docs", "docs"))
    listed(raw=raw)
    say(sorted(safepath.ROOTS) == ["notes"], f"{what}: no folder is served")
listed(src("docs", "docs"))
os.unlink(LIST)
safepath.refresh_sources()
say(sorted(safepath.ROOTS) == ["notes"], "a deleted list: no folder is served")

# ── with no edit area nothing is editable ───────────────────────────────────
for rel in ("", "work", "../x", ".ssh"):
    os.environ["BOTHY_FILES_EDIT_REL"] = rel
    listed(src("proj", "projects", write=True), src("x", "plain"))
    say("proj" not in safepath.WRITABLE_ROOTS, f"edit area {rel!r} (not the mounted one): nothing is editable")

# ── the write verbs, through the real handler ───────────────────────────────
os.environ["BOTHY_FILES_EDIT_REL"] = "projects"
listed(src("proj", "projects", write=True), src("docs", "docs"))
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()


def call(route: str, body: dict) -> int:
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request("POST", route, body=json.dumps(body), headers={"Content-Type": "application/json"})
    r = c.getresponse()
    r.read()
    c.close()
    return r.status


got = call("/write", {"root": "proj", "path": "app/new.txt", "content": "hi\n"})
say(got == 200 and os.path.isfile(os.path.join(BASE, "projects/app/new.txt")), "a write into an editable folder lands", str(got))
got = call("/write", {"root": "docs", "path": "new.txt", "content": "hi\n"})
say(got == 403 and not os.path.exists(os.path.join(BASE, "docs/new.txt")), "a write into a read-only folder is 403", str(got))
got = call("/delete", {"root": "docs", "path": "n.md"})
say(got == 403 and os.path.exists(os.path.join(BASE, "docs/n.md")), "a delete from a read-only folder is 403", str(got))
got = call("/delete", {"root": "proj", "path": "app/new.txt"})
say(got == 200 and not os.path.exists(os.path.join(BASE, "projects/app/new.txt")), "a delete from an editable folder works", str(got))
# ── /git/diff is one file, under the same rules ─────────────────────────────
def git(d: str, *args: str) -> None:
    subprocess.run(["git", "-C", d, "-c", "user.email=a@example.test", "-c", "user.name=a", *args],
                   check=True, capture_output=True)


def get(route: str, **q: str) -> tuple[int, str]:
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
    c.request("GET", route + "?" + urllib.parse.urlencode(q))
    r = c.getresponse()
    out = r.status, r.read().decode("utf-8", "replace")
    c.close()
    return out


# a dotfiles repository at the base, a project that tracks its secrets/
tracked = [".ssh/id_ed25519", ".bashrc", "install/stack/.env", "projects/app/secrets/t", "projects/app/src/a.txt"]
put("projects/app/old/secrets/gone")
git(BASE, "init", "-q")
git(BASE, "add", "-f", *tracked[:3])
git(BASE, "commit", "-qm", "dots")
app_repo = os.path.join(BASE, "projects/app")
shutil.rmtree(os.path.join(app_repo, ".git"))
git(app_repo, "init", "-q")
git(app_repo, "add", "-f", "secrets/t", "src/a.txt", "old/secrets/gone")
git(app_repo, "commit", "-qm", "first")
for rel in tracked:
    put(rel, f"CANARY {rel}\n")
shutil.rmtree(os.path.join(app_repo, "old"))
listed(src("home", ""), src("proj", "projects/app", write=True))
for root, rel in (("home", "."), ("proj", "."), ("proj", "src"), ("proj", "old"), ("proj", ":(top)"), ("proj", "*")):
    if rel in (":(top)", "*"):
        call("/write", {"root": root, "path": rel, "content": "x\n"})
    for staged in ("0", "1"):
        got, body = get("/git/diff", root=root, path=rel, staged=staged)
        say("CANARY" not in body and "gone" not in body.replace("is gone", ""),
            f"/git/diff {root} {rel!r} staged={staged} shows no other file", f"{got} {body[:160]}")
got, body = get("/git/diff", root="proj", path="src/a.txt")
say(got == 200 and "CANARY projects/app/src/a.txt" in body, "/git/diff of one served file works", f"{got} {body[:160]}")
for rel in ("src/a.txt", "."):
    got, body = get("/history", root="proj", path=rel)
    say(got == 200 and "first" in body and "CANARY" not in body, f"/history of {rel!r} still answers", f"{got} {body[:160]}")
srv.shutdown()

# ── a path no filesystem call can take ──────────────────────────────────────
try:
    listed(src("docs", "docs\ud800"))
    say(sorted(safepath.ROOTS) == ["notes"], "a lone surrogate in the list: no folder is served, and no crash")
except ValueError as e:
    say(False, "a lone surrogate in the list: no folder is served, and no crash", type(e).__name__)
put("caf\udce9/a.txt")
listed(src("latin", "caf\udce9"))
say("latin" in safepath.ROOTS and not refused("latin", "a.txt"), "a real non-UTF-8 folder name is still served")

# ── search-all order with no admin folder is the dev box's ──────────────────
listed()
_roots, _writable = safepath.ROOTS, safepath.WRITABLE_ROOTS
safepath.ROOTS = {n: os.path.join(TMP, "order-" + n) for n in ("stacks", "notes", "projects")}
safepath.WRITABLE_ROOTS = {"stacks", "notes"}
say(app.searchable_roots() == ["notes", "projects", "stacks"], "static roots are searched alphabetically",
    str(app.searchable_roots()))
safepath.ROOTS, safepath.WRITABLE_ROOTS = _roots, _writable

# ── the installed list is the dev box's ─────────────────────────────────────
with open(os.path.join(SVC, "policy.toml"), "rb") as fh:
    dev = tomllib.load(fh)
inst = tomllib.loads(policy)
say(inst["base"]["checkout_deny_paths"] == dev["roots"]["stacks"]["deny_paths"],
    "checkout_deny_paths is the dev box's roots.stacks.deny_paths, word for word")
say(inst["config"]["fields"] == dev["config"]["fields"] and inst["write"] == dev["write"]
    and inst["config"]["deny_prefixes"] == dev["config"]["deny_prefixes"]
    and inst["config"]["deny_relpaths"] == dev["config"]["deny_relpaths"],
    "the config fields, their refusals and the cautions are the dev box's")
say(set(sources.DENY_TOP) >= set(dev["roots"]["home"]["deny_toplevel"])
    and set(sources.DENY_PARTS) <= set(inst["deny"]["components"]),
    "the base rules cover the dev box's home policy")

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{bad} failed" if bad else "\nall pass")
sys.exit(1 if bad else 0)

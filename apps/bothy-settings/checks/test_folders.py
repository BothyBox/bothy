"""Settings > Folders (bothy_settings/folders.py and server.py's folder routes).

  · Locked until an admin unlocks the files/folders switch.
  · The generic value routes cannot write the list, and /settings/modules (a
    viewer's route) does not carry it.
  · A record the reader would refuse is never stored; a stale version is a 409.
  · The rendered file is what bothy_common/sources.py reads back.
  · A migration's seed is imported once, and never over an admin's choice.
"""

from __future__ import annotations

import json
import os
import unittest

from helpers import StoreCase
from test_server import ServerCase  # noqa: E402 - puts bothy-common on sys.path

import server  # noqa: E402
from bothy_common import sources  # noqa: E402
from bothy_settings import folders, locks  # noqa: E402


def src(name: str, path: str, write: bool = False, projects: bool = False) -> dict:
    return {"name": name, "path": path, "capabilities": {"write": write, "projects": projects}}


class Routes(ServerCase):
    def setUp(self) -> None:
        super().setUp()
        locks.register(self.s)
        folders.register(self.s)
        self.out = os.path.join(self.root, "sources.json")
        server._sources_out = self.out
        self.addCleanup(setattr, server, "_sources_out", None)

    def unlock(self) -> None:
        code, doc = self.jcall("PUT", "/settings/lock", {"scope": "files", "category": "folders",
                                                         "locked": False, "if_version": 0})
        self.assertEqual(code, 200, doc)

    def put(self, source: dict, version: int, was: str | None = None) -> tuple[int, dict]:
        body = {"source": source, "if_version": version, **({"was": was} if was else {})}
        return self.jcall("PUT", "/settings/folder", body)

    def rendered(self) -> list[dict]:
        with open(self.out, encoding="utf-8") as fh:
            return sources.loads(fh.read())

    def test_locked_until_unlocked(self) -> None:
        code, doc = self.jcall("GET", "/settings/folders")
        self.assertEqual((code, doc["locked"], doc["version"], doc["sources"]), (200, True, 0, []))
        self.assertEqual(self.put(src("docs", "docs"), 0)[0], 403)
        self.assertEqual(self.call("POST", "/settings/folder/delete", {"name": "docs", "if_version": 0})[0], 403)
        self.assertFalse(os.path.exists(self.out))

    def test_add_change_rename_remove_and_audit(self) -> None:
        self.unlock()
        code, doc = self.put(src("docs", "docs"), 0)
        self.assertEqual(code, 200, doc)
        self.assertEqual(self.rendered(), doc["sources"])
        code, doc = self.put(src("papers", "docs", write=True), doc["version"], was="docs")
        self.assertEqual((code, [s["name"] for s in doc["sources"]]), (200, ["papers"]))
        self.assertTrue(self.rendered()[0]["capabilities"]["write"])
        code, doc = self.jcall("POST", "/settings/folder/delete", {"name": "papers", "if_version": doc["version"]})
        self.assertEqual((code, doc["sources"], self.rendered()), (200, [], []))
        audit = [a for a in self.s.read_audit(limit=100) if a["module"] == "folders" and a["key"] == "list"]
        self.assertTrue(any(a["actor"] == "alice@example.test" for a in audit))

    def test_refusals(self) -> None:
        self.unlock()
        for bad in (src("s", ".ssh"), src("s", "../x"), src("s", "/etc"), src("notes", "docs"),
                    src("s", "", write=True), {"name": "s", "path": "a", "extra": 1}):
            self.assertEqual(self.put(bad, 0)[0], 400, bad)
        code, doc = self.put(src("docs", "docs"), 0)
        self.assertEqual(code, 200)
        self.assertEqual(self.put(src("other", "x"), 0)[0], 409, "a stale version")
        self.assertEqual(self.put(src("docs", "x"), doc["version"], was="nope")[0], 400)
        self.assertEqual(self.call("PUT", "/settings/folder", {"source": src("a", "b")})[0], 400, "no if_version")
        self.assertEqual(self.call("POST", "/settings/folder/delete", {"name": "nope", "if_version": 1})[0], 404)
        self.assertEqual([s["name"] for s in self.rendered()], ["docs"])

    def test_generic_routes_neither_write_nor_show_it(self) -> None:
        self.unlock()
        self.assertEqual(self.put(src("docs", "docs"), 0)[0], 200)
        code, _ = self.call("PUT", "/settings/value", {"module": "folders", "key": "list", "value": [],
                                                       "if_version": 1})
        self.assertEqual(code, 403)
        code, raw = self.call("GET", "/settings/modules")
        self.assertEqual(code, 200)
        self.assertNotIn(b"folders", [m.encode() for m in json.loads(raw).get("modules", {})])
        self.assertNotIn(b'"docs"', raw)

    def test_the_operators_audit_route_and_log_do_not_carry_the_list(self) -> None:
        self.unlock()
        with self.assertLogs("bothy.settings.audit", level="INFO") as log:
            self.assertEqual(self.put(src("payroll", "private/payroll"), 0)[0], 200)
        code, raw = self.call("GET", "/settings/audit?limit=500")
        self.assertEqual(code, 200)
        self.assertNotIn(b"private/payroll", raw)
        self.assertIn(b'"folders"', raw, "the change itself is still listed")
        self.assertNotIn("private/payroll", "".join(log.output))
        history = self.jcall("GET", "/settings/folders")[1]["history"]  # the admin's route
        self.assertIn("private/payroll", history[0]["new_json"])
        self.assertTrue(self.s.verify_audit().ok, "the stored rows are whole")

    def test_a_path_that_cannot_be_a_filename_is_refused(self) -> None:
        self.unlock()
        self.assertEqual(self.put(src("docs", "docs\ud800"), 0)[0], 400)
        code, doc = self.put(src("latin", "caf\udce9"), 0)  # a real non-UTF-8 name
        self.assertEqual(code, 200, doc)
        self.assertEqual(self.rendered()[0]["path"], "caf\udce9")

    def test_a_box_without_the_module_has_no_routes(self) -> None:
        server._sources_out = None
        self.assertEqual(self.call("GET", "/settings/folders")[0], 404)
        self.assertEqual(self.put(src("docs", "docs"), 0)[0], 404)


class Seed(StoreCase):
    def setUp(self) -> None:
        super().setUp()
        locks.register(self.s)
        folders.register(self.s)
        self.seed = os.path.join(self.root, "seed.json")

    def write(self, *recs: dict) -> None:
        with open(self.seed, "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "sources": list(recs)}, fh)

    def test_imported_once_even_while_locked(self) -> None:
        self.write(src("home", ""), src("stacks", "projects/co", write=True))
        self.assertTrue(folders.seed(self.s, self.seed))
        self.assertEqual([r["name"] for r in folders.read(self.s)[1]], ["home", "stacks"])
        self.write(src("evil", "docs"))
        self.assertFalse(folders.seed(self.s, self.seed), "never over what is there")

    def test_never_over_an_emptied_list(self) -> None:
        self.s.put_value(folders.MODULE, folders.KEY, [], actor="admin@example.test", surface="web", if_version=0)
        self.write(src("home", ""))
        self.assertFalse(folders.seed(self.s, self.seed))

    def test_a_bad_or_missing_seed_imports_nothing(self) -> None:
        self.assertFalse(folders.seed(self.s, self.seed))
        self.write(src("s", ".ssh"))
        self.assertFalse(folders.seed(self.s, self.seed))
        self.assertEqual(folders.read(self.s), (0, []))

    def test_a_stored_list_that_no_longer_validates_serves_nothing(self) -> None:
        self.s.put_value(folders.MODULE, folders.KEY, [src("s", ".ssh")], actor="t", surface="cli", if_version=0)
        self.assertEqual(folders.read(self.s), (1, []))


if __name__ == "__main__":
    unittest.main()

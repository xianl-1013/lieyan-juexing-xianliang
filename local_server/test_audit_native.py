import base64
import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from audit_native import Audit, REMOTE, full_id, native_suffix


class AuditTests(unittest.TestCase):
    def test_compressed_uuid_preserves_subasset_and_short_pack_id(self):
        uid = "49e49437-96aa-44df-9999-5d58ddc85084"
        compact = "49" + base64.b64encode(bytes.fromhex(uid.replace("-", "")[2:])).decode()
        self.assertEqual(full_id(compact + "@6c48a"), uid + "@6c48a")
        self.assertEqual(full_id("1234abcd"), "1234abcd")

    def test_native_formats_and_nested_font_filename(self):
        self.assertEqual(native_suffix([], [[{"fmt": "7@93_4"}]]), [".astc", ".webp"])
        header = [0, [], [], [["cc.TTFFont", ["_name", "_native"]]], [[0, 1, 1]]]
        self.assertEqual(native_suffix(header, [[[0, "fonts/original.ttf"]]]), ["/fonts/original.ttf"])

    def test_manifests_overrides_redirects_and_declared_chunks(self):
        current = REMOTE + "map/"
        base = "/3/remote/map/"
        gfx = REMOTE + "guiimages/"
        current_asset = current + "native/ab/ab.exact.astc"
        old_asset = base + "native/ab/ab.old.astc"
        reused_asset = base + "native/ab/ab.exact.astc"
        documents = {
            REMOTE + "bundle.manifest": {
                "bundles": [{"bundle": "map", "ver": "new"}, {"bundle": "guiimages", "ver": "g"}],
                "base_bundles": {"bundles": [{"bundle": "map", "ver": "base"}]}},
            current + "bundle.new.json": {"town": ["ab", "exact", 33]},
            base + "bundle.base.json": {"town": ["ab", "old", 1], "same": ["ab", "exact", 1]},
            gfx + "cc.config.g.json": {
                "uuids": ["aa", "bb", "cc", "dd"], "hasPreloadScript": False,
                "redirect": [3, 0], "deps": ["absent"], "importBase": "import", "nativeBase": "native",
                "versions": {"import": [0, "x", 1, "y", 3, "z"], "native": []},
                "extensionMap": {".ccon": [0, 1]}, "packs": {}, "paths": {}},
            gfx + "import/aa/aa.x.json": {"version": 1, "document": [{"__type__": "cc.AnimationClip"}],
                                         "chunks": [".bin", ".02.bin"]},
        }
        files = {path: json.dumps(doc).encode() for path, doc in documents.items()}
        files.update({current_asset: b"texture", reused_asset: b"texture", gfx + "index.g.js": b"index",
                      gfx + "import/aa/aa.x.bin": b"chunk"})
        service = SimpleNamespace(
            recovered_files={}, base_prefix="/3/remote/", project={"version": "209018"},
            available_sources=lambda: files, locate=lambda path, sources: "capture" if path in sources else None,
            get=lambda path, _origin: (files[path],))
        audit = Audit(service, verify_bytes=True)
        audit.run()
        with tempfile.TemporaryDirectory() as tmp:
            summary = audit.write(Path(tmp))
        paths = {row[0] for row in audit.rows.values()}
        self.assertIn(current_asset, paths)
        self.assertIn(reused_asset, paths)
        self.assertNotIn(old_asset, paths)
        self.assertIn(gfx + "index.g.js", paths)
        self.assertNotIn(gfx + "import/dd/dd.z.json", paths)
        self.assertNotIn(gfx + "import/bb/bb.y.bin", paths)
        self.assertIn(gfx + "import/aa/aa.x.02.bin", paths)
        self.assertEqual(audit.digests["/remote/map/native/ab/ab.exact.astc"], hashlib.sha256(b"texture").hexdigest())
        self.assertEqual(summary["android_astc_keys"], summary["unique_physical_keys"] - 1)
        self.assertEqual(summary["notes"]["overridden_base_records"], 1)
        self.assertEqual(summary["notes"]["missing_ccon_headers_chunk_list_unknown"], 1)
        self.assertEqual(summary["unresolved"], {"redirect-target-not-indexed": 1, "ccon-required-chunk-missing": 1})
        self.assertIsNone(audit.lookup[audit.physical_key(gfx + "import/aa/aa.x.json")])

    def test_ccon_version_covers_chunk_then_original_json_bytes(self):
        prefix = REMOTE + "prefabs"
        raw = b'{ "version":1, "document":[{"__type__":"cc.AnimationClip"}], "chunks":[".bin"] }'
        chunk = b"clip data"
        revision = hashlib.md5(chunk + raw).hexdigest()[:5]
        stem = prefix + "/import/aa/aa." + revision
        config = {"uuids": ["aa"], "redirect": [], "deps": [], "importBase": "import",
                  "nativeBase": "native", "versions": {"import": [0, revision], "native": []},
                  "extensionMap": {".ccon": [0]}, "packs": {}, "paths": {}}
        files = {prefix + "/cc.config.x.json": json.dumps(config).encode(), stem + ".json": raw,
                 stem + ".bin": chunk}
        service = SimpleNamespace(base_prefix="/3/remote/", project={"version": "209018"}, available_sources=lambda: files,
                                  locate=lambda path, sources: "capture" if path in sources else None,
                                  get=lambda path, _origin: (files[path],))
        good = Audit(service, verify_bytes=True)
        good.cocos("prefabs", "x")
        self.assertEqual(good.counts["ccon_groups_version_verified"], 1)
        files[stem + ".bin"] = b"other revision"
        bad = Audit(service, verify_bytes=True)
        bad.cocos("prefabs", "x")
        self.assertEqual(bad.issues[-1][-1], "ccon-group-version-mismatch")
        with tempfile.TemporaryDirectory() as tmp:
            summary = bad.write(Path(tmp))
            with (Path(tmp) / "missing.csv").open(encoding="utf-8-sig") as f:
                missing = {row["request_path"]: row for row in csv.DictReader(f)}
        self.assertEqual(summary["android_astc_available"], 1)  # Only the config.
        self.assertEqual(summary["android_astc_missing"], 3)  # The script and both CCON members.
        for ext in (".bin", ".json"):
            self.assertIn(stem + ext, missing)
            self.assertEqual(missing[stem + ext]["source"], "")
            self.assertEqual(missing[stem + ext]["local_sha256"], hashlib.sha256(files[stem + ext]).hexdigest())
        files[stem + ".json"] = b"corrupt"
        broken = Audit(service, verify_bytes=True)
        broken.cocos("prefabs", "x")
        self.assertEqual(broken.issues[-1][-1], "invalid-ccon-header")
        self.assertIsNone(broken.lookup[broken.physical_key(stem + ".json")])


if __name__ == "__main__":
    unittest.main()

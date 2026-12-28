"""Exact-version recovery for incomplete and zipped Cocos cache exports."""

import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from resources import Resources


GUI = "remote/guiimages/native/d7/d7edb781-2b2c-499b-be2d-a423b67b7e21"
TEXTURE = GUI + ".e2c11.astc"
OLD_TEXTURE = GUI + ".abcd1.astc"


class ResourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "assets"
        builtin = self.root / "builtin"
        builtin.mkdir(parents=True)
        (self.root / "project.manifest").write_text('{"version":"100588","assets":{}}')
        (builtin / "manifest.json").write_text('{"version":"100588","bundles":[]}')
        (builtin / "old.astc").write_bytes(b"packaged version")
        (builtin / "builtinlist.json").write_text(json.dumps({"files": {
            "remote/bundle.manifest": {"url": "manifest.json"}, OLD_TEXTURE: {"url": "old.astc"}}}))

    def write_archive(self, file, prefix):
        files = {TEXTURE: {"url": "guiimages/blob.astc"}, OLD_TEXTURE: {"url": "guiimages/old.astc"},
                 "remote/bundle.manifest": {"url": "manifest.json"}}
        with ZipFile(file, "w") as archive:
            archive.writestr(prefix + "cacheList.json", json.dumps({"files": files}))
            archive.writestr(prefix + "guiimages/blob.astc", b"requested version")
            archive.writestr(prefix + "guiimages/old.astc", b"shadow")
            archive.writestr(prefix + "manifest.json", b"shadow")

    def test_incomplete_export_uses_exact_zip_key_lazily(self):
        directory = self.tmp / "gamecaches"
        directory.mkdir()
        (directory / "cacheList.json").write_text(json.dumps({"files": {TEXTURE: {"url": "absent.astc"}}}))
        self.write_archive(self.tmp / "gamecaches-209018.zip", "gamecaches/")
        with patch("resources.ZipFile", wraps=ZipFile) as open_zip:
            resources = Resources(self.root, packaged=True, cache_directory=directory)
            self.addCleanup(resources.close)
            self.assertEqual(resources.get("/" + OLD_TEXTURE, "")[0], b"packaged version")
            open_zip.assert_not_called()
            with ThreadPoolExecutor(max_workers=4) as pool:
                bodies = list(pool.map(lambda _: resources.get("/" + TEXTURE, "")[0], range(4)))
            self.assertEqual(bodies, [b"requested version"] * 4)
            open_zip.assert_called_once()
            with self.assertRaises(FileNotFoundError):
                resources.get("/" + GUI + ".unknown.astc", "")
            self.assertIn(b"100588", resources.get("/remote/bundle.manifest", "")[0])

    def test_release_export_without_extraction(self):
        capture = self.tmp / "cocos-local-cache.zip"
        self.write_archive(capture, "MuMu-209018/gamecaches/")
        resources = Resources(self.root, packaged=True, cache_directory=capture)
        self.addCleanup(resources.close)
        self.assertEqual(resources.get("/2006/android/" + TEXTURE, "")[0], b"requested version")

    def recovered_root(self):
        root = self.tmp / "MuMu-209018"
        hot = root / "hotupdate-asset"
        (hot / "src").mkdir(parents=True)
        (root / "remote").mkdir()
        (self.root / "assets/main").mkdir(parents=True)
        settings = {"assets": {"remoteBundles": ["guiimages", "map"],
                               "bundleVers": {"guiimages": "be8dc", "map": "2fbc9"}}}
        required = {"src/settings.1fa17.json": json.dumps(settings).encode(),
                    "assets/main/index.f2812.js": b"209018-main"}
        (hot / "src/settings.1fa17.json").write_bytes(required["src/settings.1fa17.json"])
        (self.root / "assets/main/index.f2812.js").write_bytes(required["assets/main/index.f2812.js"])
        (hot / "project.manifest").write_text(json.dumps({
            "version": "1.0.209018.1022", "assets": {
                k: {"md5": hashlib.md5(v).hexdigest(), "size": len(v)} for k, v in required.items()}}))
        (root / "remote/bundle.manifest").write_text(json.dumps({
            "version": "209018", "bundles": [{"bundle": "guiimages", "ver": "be8dc"}, {"bundle": "map", "ver": "2fbc9"}],
            "base_bundles": {"dirname": "3", "bundles": [{"bundle": "map", "ver": "672dc"}]}}))
        return root

    def test_native_hot_update_uses_exact_versions(self):
        root = self.recovered_root()
        self.write_archive(root / "gamecaches-209018.zip", "gamecaches/")
        maps = root / "remote/map"
        maps.mkdir()
        (maps / "bundle.672dc.json").write_bytes(b"base map")
        (maps / "bundle.stale.json").write_bytes(b"another cached build")
        r = Resources(root, native_209018=True, builtin_root=self.root)
        self.addCleanup(r.close)
        prefix = "/2006/android/"
        manifest = json.loads(r.get(prefix + "data/project.manifest", "http://127.0.0.1:18401")[0])
        self.assertEqual(manifest["packageUrl"], "http://127.0.0.1:18401/2006/android/data/")
        self.assertEqual(json.loads(r.get(prefix + "remote/bundle.manifest", "")[0])["version"], "209018")
        self.assertEqual(r.get(prefix + "data/assets/main/index.f2812.js", "")[0], b"209018-main")
        self.assertEqual(r.get("/3/remote/map/bundle.672dc.json", "")[0], b"base map")
        self.assertEqual(r.get(prefix + TEXTURE, "")[0], b"requested version")
        with self.assertRaises(FileNotFoundError):
            r.get("/3/remote/map/bundle.stale.json", "")

    def test_native_hot_update_checks_unchanged_files_before_reuse(self):
        root = self.recovered_root()
        (self.root / "assets/main/index.f2812.js").write_bytes(b"100588-main")
        with self.assertRaisesRegex(ValueError, "assets/main/index.f2812.js"):
            Resources(root, native_209018=True, builtin_root=self.root)

    def test_shared_native_requires_exact_uuid_version_and_payload_hash(self):
        root = self.recovered_root()
        directory = root / "remote/map/native/d7"
        directory.mkdir(parents=True)
        data = b"shared image"
        revision = hashlib.md5(data).hexdigest()[:5]
        filename = f"d7edb781-2b2c-499b-be2d-a423b67b7e21.{revision}.astc"
        file = directory / filename
        file.write_bytes(data)
        resources = Resources(root, native_209018=True, builtin_root=self.root)
        self.addCleanup(resources.close)
        request = "/2006/android/remote/guiimages/native/d7/" + filename
        self.assertEqual(resources.get(request, "")[0], data)
        with self.assertRaises(FileNotFoundError):
            resources.get(request.replace(revision, "bad00"), "")
        file.write_bytes(b"different source file")
        with self.assertRaises(FileNotFoundError):
            resources.get(request, "")

    def test_supplemental_zip_and_partial_directory_share_nested_and_import_files(self):
        root = self.recovered_root()
        capture = self.tmp / "extra.zip"
        path = "remote/map/import/d7/d7edb781-2b2c-499b-be2d-a423b67b7e21@85fca"
        rev = hashlib.md5(b"json", usedforsecurity=False).hexdigest()[:5]
        path += f".{rev}.json"
        partial = root / "gamecaches"
        partial.mkdir()
        (partial / "cacheList.json").write_text(json.dumps({"files": {path: {"url": "absent.json"}}}))
        font = "remote/map/native/d7/d7edb781-2b2c-499b-be2d-a423b67b7e21"
        rev = hashlib.md5(b"font", usedforsecurity=False).hexdigest()[:5]
        font += f".{rev}/Chinese.ttf"
        with ZipFile(capture, "w") as archive:
            archive.writestr("cacheList.json", json.dumps({"files": {
                "https://cdn.invalid/3/" + path: {"url": "import.json"},
                font: {"url": "correct.ttf"}
            }}))
            archive.writestr("import.json", b"json")
            archive.writestr("correct.ttf", b"font")
        resources = Resources(root, native_209018=True, builtin_root=self.root, extra_caches=[capture])
        self.addCleanup(resources.close)
        sources = resources.available_sources()
        self.assertEqual(sources[path], str(capture))
        for key, body in [(font, b"font"), (path, b"json")]:
            alias = "/" + key.replace("remote/map/", "remote/guiimages/")
            self.assertIn("跨包", resources.locate(alias, sources))
            self.assertEqual(resources.get(alias, "")[0], body)
        self.assertIsNone(resources.locate("/" + font.replace("Chinese", "Japanese"), sources))

    def test_conflicting_timestamp_records_require_a_unique_match(self):
        root = self.recovered_root()
        cache = root / "gamecaches"
        cache.mkdir()
        uuid = "remote/guiimages/native/d7/d7edb781-2b2c-499b-be2d-a423b67b7e21."
        rev = hashlib.md5(b"selected", usedforsecurity=False).hexdigest()[:5]
        key = uuid + rev + ".png"
        (cache / "cacheList.json").write_text(json.dumps({"files": {
            key + "?v=0": {"url": "a.png"}, key + "?v=1": {"url": "b.png"},
        }}))
        (cache / "a.png").write_bytes(b"selected")
        (cache / "b.png").write_bytes(b"stale")
        resources = Resources(root, native_209018=True, builtin_root=self.root)
        self.addCleanup(resources.close)
        self.assertEqual(resources.get("/" + key, "")[0], b"selected")
        (cache / "a.png").write_bytes(b"other")
        self.assertNotIn(key, resources.available_sources())
        with self.assertRaises(FileNotFoundError):
            resources.get("/" + key, "")

    def test_native_sees_new_files_under_manifest_bundles(self):
        root = self.recovered_root()
        resources = Resources(root, native_209018=True, builtin_root=self.root)
        self.addCleanup(resources.close)
        with self.assertRaises(FileNotFoundError):
            resources.get("/" + TEXTURE, "")
        for bundle in ("guiimages", "unlisted"):
            key = TEXTURE.replace("guiimages", bundle)
            file = root / key
            file.parent.mkdir(parents=True)
            file.write_bytes(b"new resource")
        self.assertEqual(resources.get("/" + TEXTURE, "")[0], b"new resource")
        self.assertIn(TEXTURE, resources.available_sources())
        with self.assertRaises(FileNotFoundError):
            resources.get("/" + TEXTURE.replace("guiimages", "unlisted"), "")

    def test_animation_delimiter_changes_only_native_response(self):
        root = self.recovered_root()
        bundle = root / "remote/bundle.manifest"
        manifest = json.loads(bundle.read_bytes())
        manifest["base_bundles"]["bundles"].append({"bundle": "anims", "ver": "ee123"})
        bundle.write_text(json.dumps(manifest))
        frame = b'{"offset":{"x":0,"y":0},"rect":{"x":0,"y":0,"w":1,"h":2}}'
        prefix = b'{"anim":{"00":{"interval":10,"frames":[' + frame
        original, served = prefix + frame + b']}}}', prefix + b"," + frame + b']}}}'
        key = "remote/anims/native/17/1742df7a-8ced-405e-a5e9-2a5320e6ccf4.0c900.mjson"
        file = root / key
        file.parent.mkdir(parents=True)
        file.write_bytes(original)
        native = Resources(root, native_209018=True, builtin_root=self.root)
        plain = Resources(root)
        self.addCleanup(native.close)
        self.addCleanup(plain.close)
        rule = (hashlib.sha256(original).hexdigest(), len(prefix), hashlib.sha256(served).hexdigest())
        with patch.dict("art_validation.ANIMATION_REPAIRS", {key: rule}):
            self.assertEqual(native.get("/3/" + key, "")[0], served)
            self.assertEqual(plain.get("/3/" + key, "")[0], original)
            self.assertEqual(file.read_bytes(), original)
            file.write_bytes(original + b" ")
            self.assertEqual(native.get("/3/" + key, "")[0], original + b" ")

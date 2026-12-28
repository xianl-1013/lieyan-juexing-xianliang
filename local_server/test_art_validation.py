import base64
import hashlib
import io
import json
import unittest
from email.message import Message
from unittest.mock import patch

from PIL import Image

from art_validation import ANIMATION_REPAIRS, runtime_animation, verify_art, verify_response_md5


UUID = "49e49437-96aa-44df-9999-5d58ddc85084"


def asset(bundle, section, suffix, body):
    rev = hashlib.md5(body, usedforsecurity=False).hexdigest()[:5]
    return f"/2006/android/remote/{bundle}/{section}/49/{UUID}.{rev}.{suffix}"


class ArtValidationTests(unittest.TestCase):
    def test_astc_and_shared_revision(self):
        header = b"\x13\xab\xa1\x5c\x06\x06\x01\x07\x00\x00\x06\x00\x00\x01\x00\x00"
        data = header + bytes(32)
        path = asset("map", "native", "astc", data)
        self.assertEqual(verify_art(path, data), "md5-prefix+format")
        other = data[:-1] + b"x"
        with self.assertRaises(ValueError):
            verify_art(path, other)
        self.assertEqual(verify_art(path, other, allow_shared_revision=True), "manifest-format-only")
        with self.assertRaises(ValueError):
            verify_art(path.replace("/map/", "/guiimages/"), other, allow_shared_revision=True)
        for bad in (header, data + b"x", data[:4] + b"\x01" + data[5:], b"<html/>"):
            with self.assertRaises(ValueError):
                verify_art(asset("map", "native", "astc", bad), bad, allow_shared_revision=True)

    def test_static_images(self):
        for suffix, fmt in (("png", "PNG"), ("jpg", "JPEG"), ("webp", "WEBP")):
            stream = io.BytesIO()
            Image.new("RGB", (7, 3), "red").save(stream, format=fmt)
            data = stream.getvalue()
            path = asset("guiimages", "native", suffix, data)
            self.assertEqual(verify_art(path, data), "md5-prefix+format")
            with self.assertRaises(ValueError):
                verify_art(asset("guiimages", "native", suffix, data[:-1]), data[:-1])
            if fmt == "PNG":
                self.assertEqual(verify_art(asset("guiimages", "native", "jpg", data), data), "md5-prefix+format")
                with self.assertRaises(ValueError):
                    verify_art(asset("login", "native", "jpg", data), data)
            if fmt == "JPEG":
                with self.assertRaises(ValueError):
                    verify_art(asset("login", "native", "png", data), data)
        stream = io.BytesIO()
        Image.new("RGB", (3, 3), "red").save(stream, "PNG", save_all=True,
                                               append_images=[Image.new("RGB", (3, 3), "blue")])
        data = stream.getvalue()
        with self.assertRaises(ValueError):
            verify_art(asset("login", "native", "png", data), data)

    def test_animation_metadata(self):
        doc = {"anim": {"00": {"interval": 100, "frames": [{"offset": {"x": -1, "y": 0},
                                                            "rect": {"x": 0, "y": 0, "w": 4, "h": 6}}]},
                        "90": {"interval": 125, "frames": []}, "sx": .91, "sy": .91}}
        data = json.dumps(doc).encode()
        path = asset("anims", "native", "mjson", data)
        self.assertEqual(verify_art(path, data), "md5-prefix+format")
        for bad in (b"{}", b'{"anim":{"00":{"frames":[],"interval":1}}}', b"<html/>"):
            with self.assertRaises(ValueError):
                verify_art(asset("anims", "native", "mjson", bad), bad)
        self.assertEqual(verify_art(asset("anims", "native", "mjson", b""), b""), "manifest-empty-md5")
        with self.assertRaisesRegex(ValueError, "unexpected empty"):
            verify_art(path, b"", allow_shared_revision=True)
        with self.assertRaises(ValueError):
            verify_art(asset("guiimages", "native", "mjson", b""), b"")
        with self.assertRaises(ValueError):
            verify_art(path, data + b" ", allow_shared_revision=True)

    def test_map_metadata(self):
        fields = dict(tileNum_X=10, tileNum_Y=4, chunkWidth=512, chunkHeigh=512, width=1024, height=512)
        doc = [1, 0, 0, [["cc.JsonAsset", ["_name", "json"], 1]], [], [[0, "chunkdata", fields]],
               0, 0, [], [], []]
        data = json.dumps(doc).encode()
        self.assertEqual(verify_art(asset("map2", "import", "json", data), data), "md5-prefix+format")
        fields["chunkWidth"] = 0
        bad = json.dumps(doc).encode()
        with self.assertRaises(ValueError):
            verify_art(asset("map2", "import", "json", bad), bad)

    def test_pinned_animation_repair(self):
        frame = b'{"offset":{"x":0,"y":0},"rect":{"x":2,"y":0,"w":4,"h":6}}'
        prefix = b'{"anim":{"00":{"interval":35,"frames":[' + frame
        original = prefix + frame + b']}}}'
        corrected = prefix + b"," + frame + b']}}}'
        path = asset("anims", "native", "mjson", original)
        key = path.removeprefix("/2006/android/")
        rule = (hashlib.sha256(original).hexdigest(), len(prefix), hashlib.sha256(corrected).hexdigest())
        with patch.dict(ANIMATION_REPAIRS, {key: rule}):
            self.assertEqual(verify_art(path, original), "original-json-repair")
            self.assertEqual(runtime_animation(key, original), corrected)
            self.assertEqual(runtime_animation(key + "x", original), original)
            self.assertEqual(runtime_animation(key, original + b" "), original + b" ")
            with self.assertRaises(ValueError):
                verify_art(path, original + b" ")
        with patch.dict(ANIMATION_REPAIRS, {key: (rule[0], rule[1] + 1, rule[2])}):
            with self.assertRaisesRegex(ValueError, "repair failed"):
                runtime_animation(key, original)

    def test_gui_atlas_and_animation_clip(self):
        atlas = b"ui.png\nsize: 4,4\nfilter: Linear,Linear\nitem_21\n  xy: 0, 0\n  size: 2, 3\n"
        self.assertEqual(verify_art(asset("guiimages", "native", "atlas", atlas), atlas), "md5-prefix+format")
        with self.assertRaises(ValueError):
            verify_art(asset("guiimages", "native", "atlas", b"ui.png\n"), b"ui.png\n")
        header = json.dumps({"version": 1, "document": [{"__type__": "cc.AnimationClip"}],
                             "chunks": [".bin"]}).encode()
        path = asset("prefabs", "import", "json", header + b"other")
        self.assertEqual(verify_art(path, header, allow_shared_revision=True), "manifest-format-only")
        bad = header.replace(b".bin", b"../ui.bin")
        with self.assertRaises(ValueError):
            verify_art(path, bad, allow_shared_revision=True)

    def test_path_and_type_allowlist(self):
        data = b'{}'
        for bundle, section, suffix in (("audio", "native", "ogg"), ("anims", "import", "mp4"),
                                        ("guiimages", "native", "js"), ("../guiimages", "native", "json")):
            with self.assertRaises(ValueError):
                verify_art(asset(bundle, section, suffix, data), data, allow_shared_revision=True)
        for path in ("https://example.com/remote/", "/2006/ios/remote/", "/3/../remote/"):
            unknown = asset("guiimages", "native", "png", data).replace("/2006/android/remote/", path)
            with self.assertRaisesRegex(ValueError, "path"):
                verify_art(unknown, data)

    def test_response_digests(self):
        data = b"opaque body"
        md5 = hashlib.md5(data, usedforsecurity=False)
        value = base64.b64encode(md5.digest()).decode()
        self.assertEqual(verify_response_md5({"cOnTeNt-mD5": value}, data), "content-md5")
        self.assertIsNone(verify_response_md5({"ETag": '"' + md5.hexdigest() + '"'}, data))
        for bad in (md5.hexdigest(), "malformed", base64.b64encode(bytes(16)).decode()):
            with self.assertRaises(ValueError):
                verify_response_md5({"Content-MD5": bad}, data)
        duplicates = Message()
        for _ in range(2):
            duplicates["Content-MD5"] = value
        with self.assertRaises(ValueError):
            verify_response_md5(duplicates, data)

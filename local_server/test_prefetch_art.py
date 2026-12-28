import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from prefetch_art import destination_for, pending_rows, publish, saved_intact, selected_rows


BASE = "/2006/android/remote/"
UID = "05302067-bc1d-49c6-9378-7683762c493e"


class PrefetchTests(unittest.TestCase):
    def test_visual_plan_filters_media_and_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "missing.csv"
            rows = [
                ("Android", "audio", "native", BASE + f"audio/native/05/{UID}.12345.mp3"),
                ("Android", "guiimages", "native", BASE + f"guiimages/native/05/{UID}.12345.mp4"),
                ("iOS", "guiimages", "native", BASE + f"guiimages/native/05/{UID}.12345.astc"),
                ("Android", "anims", "custom-native", BASE + f"anims/native/05/{UID}.12345.astc"),
                ("Android-base", "anims", "custom-device-fallback", f"/3/remote/anims/native/05/{UID}.12345.webp"),
                ("Android", "prefabs", "ccon-chunk", BASE + f"prefabs/import/05/{UID}.12345.01.bin"),
                ("Android", "prefabs", "ccon-json", BASE + f"prefabs/import/05/{UID}.12345.json"),
            ]
            with report.open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.writer(stream)
                writer.writerow(["platform_layer", "bundle", "kind", "request_path"])
                writer.writerows(rows)
            self.assertEqual([r[0] for r in selected_rows(report, False)], [rows[3][3], rows[6][3]])
            self.assertEqual(len(selected_rows(report, True)), 3)

    def test_resume_rechecks_ccon_chunks_and_excludes_permanent_404(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            chunk = b"pose"
            header = json.dumps({"version": 1, "document": [{"__type__": "cc.AnimationClip"}],
                                 "chunks": [".bin"]}).encode()
            rev = hashlib.md5(chunk + header).hexdigest()[:5]
            stem = BASE + f"prefabs/import/05/{UID}.{rev}"
            row = (stem + ".json", "ccon-json", "prefabs", False)
            publish(root, stem + ".bin", chunk)
            publish(root, row[0], header)
            digest = hashlib.sha256(header).hexdigest()
            size = len(header) + len(chunk)
            existing = {row[0]: ("saved", digest, size)}
            self.assertTrue(saved_intact(root, row, digest, size))
            self.assertEqual(list(pending_rows([row], existing, root, True, True)), [])
            destination_for(root, stem + ".bin").write_bytes(b"xxxx")
            self.assertEqual(list(pending_rows([row], existing, root, False, False)), [row])
            for status, expected in (("network-error", [row]), ("unverified", []), ("http-404", [])):
                existing[row[0]] = (status, "", 0)
                self.assertEqual(list(pending_rows([row], existing, root, True, False)), expected)

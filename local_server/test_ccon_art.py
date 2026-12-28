import hashlib
import json
import unittest
from unittest.mock import Mock

from ccon_art import fetch_ccon


STEM = "/2006/android/remote/prefabs/import/05/05302067-bc1d-49c6-9378-7683762c493e."


class CconArtTests(unittest.TestCase):
    def header(self, chunks, kind="cc.AnimationClip", version=1):
        return json.dumps({"version": version, "document": [{"__type__": kind}], "chunks": chunks},
                          indent=2).encode()

    def test_empty_header_and_multiple_chunks_keep_original_bytes(self):
        for suffixes in ([], [".bin"], [".02.bin", ".01.bin"]):
            with self.subTest(suffixes=suffixes):
                header = self.header(suffixes)
                bodies = [b"chunk " + ext.encode() for ext in suffixes]
                revision = hashlib.md5(b"".join(bodies) + header).hexdigest()[:5]
                stem = STEM + revision
                path = stem + ".json"
                chunks = [(stem + ext, body) for ext, body in zip(suffixes, bodies)]
                fetch = Mock(side_effect=dict(chunks).__getitem__)
                self.assertEqual(fetch_ccon(path, header, fetch), chunks + [(path, header)])
                self.assertEqual(fetch.call_count, len(chunks))

    def test_rejects_unexpected_resource_or_suffix_before_requesting_chunks(self):
        fetch = Mock()
        path = STEM + "12345.json"
        for header in (self.header([".bin"], kind="cc.AudioClip"), self.header([".bin"], version=True),
                       self.header([".bin", "/other.bin"]), self.header([".bin", ".bin"]),
                       self.header([".mp3"]), self.header([".bin?x"]), self.header([".bin", {}])):
            with self.subTest(header=header), self.assertRaises(ValueError):
                fetch_ccon(path, header, fetch)
        with self.assertRaises(ValueError):
            fetch_ccon(path.replace("/prefabs/", "/../prefabs/"), self.header([".bin"]), fetch)
        fetch.assert_not_called()

    def test_fails_if_only_the_header_matches_or_if_a_chunk_cannot_be_read(self):
        header = self.header([".bin"])
        path = STEM + hashlib.md5(header).hexdigest()[:5] + ".json"
        with self.assertRaisesRegex(ValueError, "整组"):
            fetch_ccon(path, header, lambda _: b"chunk")
        with self.assertRaises(FileNotFoundError):
            fetch_ccon(path, header, Mock(side_effect=FileNotFoundError))


if __name__ == "__main__":
    unittest.main()

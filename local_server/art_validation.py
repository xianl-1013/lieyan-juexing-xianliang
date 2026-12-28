"""Validate versioned visual assets from the 209018 Android manifests."""

import base64
import binascii
import hashlib
import io
import json
import re

ART_BUNDLES = {"guiimages", "login", "prefabs", "effects", "anims", "map", "map2"}
IMAGE_FORMATS = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}
ASTC_BLOCKS = {(4, 4), (5, 4), (5, 5), (6, 5), (6, 6), (8, 5), (8, 6), (8, 8),
               (10, 5), (10, 6), (10, 8), (10, 10), (12, 10), (12, 12)}
# Exact original and served SHA-256 values enclose one missing frame delimiter.
ANIMATION_REPAIRS = {
    "remote/anims/native/17/1742df7a-8ced-405e-a5e9-2a5320e6ccf4.0c900.mjson": (
        "a8485ca796735c212fe218e13d3bd8e3adb1890262a93d2fea82f8397c90753b", 1359,
        "f2c9e7d933b49f0239524798041597b23cbf5a8a8ce2030025b129fb53edb7ad"),
    "remote/anims/native/8d/8de36e0b-ae57-4067-a074-8df9c85343a7.e3882.mjson": (
        "8214f90a9dca5ea935590eadc0f80d5cdfc59893287be7fd76a3b0a8bf3ce232", 1977,
        "f9c4a4499c83107250248d8e602728147d7cb72e57d51b9b99426fef20ccd965"),
}


def verify_response_md5(headers, data):
    """Check the optional binary Content-MD5 value. ETags are opaque."""
    found = [v for k, v in headers.items() if k.lower() == "content-md5"]
    if not found:
        return None
    if len(found) != 1:
        raise ValueError("multiple Content-MD5 values")
    try:
        expected = base64.b64decode(found[0].strip(), validate=True)
    except (ValueError, binascii.Error, TypeError) as exc:
        raise ValueError("invalid Content-MD5 encoding") from exc
    if expected != hashlib.md5(data, usedforsecurity=False).digest():
        raise ValueError("Content-MD5 mismatch")
    return "content-md5"


def _astc(data):
    if len(data) < 16 or data[:4] != b"\x13\xab\xa1\x5c":
        return False
    bx, by, bz = data[4:7]
    w, h, depth = (int.from_bytes(data[i:i + 3], "little") for i in (7, 10, 13))
    return ((bx, by) in ASTC_BLOCKS and bz == depth == 1 and 0 < w <= 32768 and 0 < h <= 32768
            and len(data) == 16 + 16 * ((w + bx - 1) // bx) * ((h + by - 1) // by))


def _image(ext, data):
    from PIL import Image

    if ext == "png" and not data.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82"):
        return False
    if ext in ("jpg", "jpeg") and not data.endswith(b"\xff\xd9"):
        return False
    if ext == "webp" and (data[:4] != b"RIFF" or data[8:12] != b"WEBP"
                          or int.from_bytes(data[4:8], "little") != len(data) - 8):
        return False
    try:
        with Image.open(io.BytesIO(data), formats=[IMAGE_FORMATS[ext]]) as im:
            if getattr(im, "n_frames", 1) != 1 or im.width * im.height > 64 * 1024 * 1024:
                return False
            im.verify()
        with Image.open(io.BytesIO(data), formats=[IMAGE_FORMATS[ext]]) as im:
            im.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("invalid static image") from exc
    return True


def _animation(doc):
    tracks = doc.get("anim") if isinstance(doc, dict) else None
    if not isinstance(tracks, dict) or not tracks:
        return False
    has_frames = False
    for name, track in tracks.items():
        # Base-layer indexes sometimes store numeric scale beside the action tracks.
        if name in ("sx", "sy") and type(track) in (float, int):
            continue
        if not isinstance(track, dict) or type(track.get("interval")) not in (int, float):
            return False
        frames = track.get("frames")
        if not isinstance(frames, list):
            return False
        has_frames |= bool(frames)
        for frame in frames:
            if not isinstance(frame, dict):
                return False
            for key, fields in (("offset", ("x", "y")), ("rect", ("x", "y", "w", "h"))):
                if not isinstance(frame.get(key), dict) or any(
                        type(frame[key].get(f)) not in (int, float) for f in fields):
                    return False
    return has_frames


def runtime_animation(key, original):
    repair = ANIMATION_REPAIRS.get(key)
    if repair is None or hashlib.sha256(original).hexdigest() != repair[0]:
        return original
    _, offset, served_sha256 = repair
    body = original[:offset] + b"," + original[offset:]
    if hashlib.sha256(body).hexdigest() != served_sha256 or not _animation(json.loads(body)):
        raise ValueError("animation delimiter repair failed verification")
    return body


def _atlas(data):
    # Spine text atlas. Each blank-line-separated page starts with a texture name.
    pages = re.split(r"\n\s*\n", data.decode("utf-8-sig").replace("\r\n", "\n").strip())
    for page in pages:
        lines = [s.strip() for s in page.splitlines()]
        if not lines or not re.fullmatch(r"[\w .-]+\.(?:png|jpe?g|webp)", lines[0], re.I):
            return False
        groups = [{}]
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            if sep:
                if not re.fullmatch(r"[A-Za-z]+", name) or not value.strip():
                    return False
                groups[-1][name] = value.strip()
            elif re.fullmatch(r"[\w ./-]+", name):
                groups.append({})
            else:
                return False
        if len(groups) < 2 or "filter" not in groups[0]:
            return False
        for region in groups[1:]:
            if "bounds" in region:
                if not re.fullmatch(r"\d+,\s*\d+,\s*\d+,\s*\d+", region["bounds"]):
                    return False
            elif not all(re.fullmatch(r"\d+,\s*\d+", region.get(k, "")) for k in ("xy", "size")):
                return False
    return True


def _import_format(bundle, doc):
    if bundle == "prefabs" and isinstance(doc, dict):
        objects, chunks = doc.get("document"), doc.get("chunks")
        if (type(doc.get("version")) is int and doc["version"] == 1 and isinstance(objects, list)
                and objects and isinstance(objects[0], dict) and objects[0].get("__type__") == "cc.AnimationClip"
                and isinstance(chunks, list) and all(isinstance(s, str) and
                re.fullmatch(r"(?:\.\d+)?\.bin", s) for s in chunks) and len(set(chunks)) == len(chunks)):
            return "ccon"
        return None
    if not (isinstance(doc, list) and len(doc) in (6, 11) and doc[0] == 1
            and isinstance(doc[3], list) and isinstance(doc[5], list) and doc[5]):
        return None
    classes = {c[0] if isinstance(c, list) else c for c in doc[3]
               if isinstance(c, str) or (isinstance(c, list) and c and isinstance(c[0], str))}
    if bundle in ("map", "map2") and classes == {"cc.JsonAsset"}:
        item = doc[5][0]
        if (isinstance(item, list) and len(item) == 3 and item[1] == "chunkdata" and isinstance(item[2], dict)
                and all(type(item[2].get(k)) is int and item[2][k] > 0
                        for k in ("tileNum_X", "tileNum_Y", "chunkWidth", "chunkHeigh", "width", "height"))):
            return "map"
    if bundle == "guiimages" and "cc.SpriteFrame" in classes:
        return "sprite"
    if bundle == "prefabs" and {"cc.Node", "cc.Prefab"} <= classes:
        return "prefab"
    return None


def verify_art(request_path: str, data: bytes, *, allow_shared_revision=False) -> str:
    from resources import ASSET_KEY

    key = re.sub(r"^/(?:2006/android/|3/)?(?=remote/)", "", request_path)
    match = ASSET_KEY.fullmatch(key)
    if not (key.startswith("remote/") and match and match[1] in ART_BUNDLES
            and match[4].startswith(match[3]) and len(key.split("/")) == 5):
        raise ValueError("unsupported art path")
    bundle, section, ext = match[1], match[2].split("/", 1)[0], key.rsplit(".", 1)[1]
    shared = False
    valid = False
    if section == "native":
        if ext == "astc" or ext in IMAGE_FORMATS:
            # Several original guiimages JPEG paths contain version-matched PNGs.
            actual_ext = "png" if bundle == "guiimages" and ext == "jpg" and data.startswith(b"\x89PNG\r\n\x1a\n") else ext
            # The original 2400x1080 login artwork is a JFIF payload with a .png filename.
            if (key == "remote/login/native/94/94bcf980-464f-4eb7-941f-824f60de2bec.2058a.png"
                    and hashlib.sha256(data).hexdigest() == "bf5db1b26cdcdeeca3ef4a2b8f2b9508047b61410ec247b289511ccc333b843c"):
                actual_ext = "jpg"
            valid = _astc(data) if ext == "astc" else _image(actual_ext, data)
            shared = bundle in ("map", "map2", "anims") and ext in ("astc", "webp")
        elif bundle == "anims" and ext == "mjson":
            if not data:
                if match[5] == "d41d8":
                    return "manifest-empty-md5"
                raise ValueError("unexpected empty animation metadata from source")
            if key in ANIMATION_REPAIRS and runtime_animation(key, data) != data:
                return "original-json-repair"
            valid = _animation(json.loads(data))
        elif bundle == "guiimages" and ext == "atlas":
            valid = _atlas(data)
    elif ext == "json":
        kind = _import_format(bundle, json.loads(data))
        valid = bool(kind)
        shared = kind == "ccon"
    if not valid:
        raise ValueError(f"invalid or unsupported visual asset: {bundle}/{section} .{ext}")
    if hashlib.md5(data, usedforsecurity=False).hexdigest().startswith(match[5]):
        return "md5-prefix+format"
    if allow_shared_revision and shared:
        return "manifest-format-only"
    raise ValueError("content does not match the five-character asset revision")

"""Rebuild the local scene from the 209018 cache and optional original APK.

Build dependencies: Pillow, texture2ddecoder. The running game only needs the
generated files in art/. Usage: python build_art.py [--apk path/to/game.apk]
"""

import argparse
import json
from contextlib import ExitStack
from pathlib import Path
from zipfile import ZipFile

from PIL import Image
import texture2ddecoder


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "MuMu-209018"
OUT = HERE / "art"


class Archive:
    def __init__(self, cache, apk):
        self.store = {}
        self.by_uuid = {}
        if apk:
            self.index(apk, "assets/builtin/", "builtinlist.json")
        self.index(cache, "gamecaches/", "cacheList.json")

    def index(self, archive, prefix, index_name):
        entries = json.loads(archive.read(prefix + index_name))["files"]
        for key, entry in entries.items():
            if not key.startswith("remote/"):
                continue
            self.store[key] = (archive, prefix + entry["url"])
            if "/native/" in key or "/import/" in key:
                uuid = key.rsplit("/", 1)[1].split(".")[0]
                self.by_uuid.setdefault(uuid, []).insert(0, key)

    def read(self, key):
        archive, member = self.store[key]
        return archive.read(member)

    def asset(self, descriptor, extension, allow_older=False):
        uuid, version, _kind = descriptor
        candidates = [key for key in self.by_uuid.get(uuid, [])
                      if key.endswith("." + extension)]
        for key in candidates:
            if key.endswith(f"/{uuid}.{version}.{extension}"):
                return key
        return candidates[0] if candidates and allow_older else None

    def bundle(self, name):
        manifest = json.loads((ROOT / "remote/bundle.manifest").read_bytes())
        resources = {}
        for section in (manifest["base_bundles"], manifest):
            spec = next(b for b in section["bundles"] if b["bundle"] == name)
            resources.update(json.loads(self.read(f"remote/{name}/bundle.{spec['ver']}.json")))
        return resources

    def image(self, key):
        data = self.read(key)
        if data[:4] != bytes.fromhex("13aba15c") or data[6] != 1:
            raise ValueError(f"Expected a 2D ASTC image: {key}")
        w = int.from_bytes(data[7:10], "little")
        h = int.from_bytes(data[10:13], "little")
        pixels = texture2ddecoder.decode_astc(data[16:], w, h, data[4], data[5])
        return Image.frombytes("RGBA", (w, h), pixels, "raw", "BGRA")


def build_map(archive):
    resources = archive.bundle("map")
    prefix = "100010/"
    data = json.loads(archive.read(archive.asset(resources[prefix + "chunkdata"], "json")))[5][0][2]
    cols = data["pathpoints"]
    # ChunkMapSystem.TileCellMask assigns bit 0 to Walk and bit 1 to Safe.
    rows = ["".join("1" if col[y] & 1 else "0" for col in cols) for y in range(len(cols[0]))]
    archive.image(archive.asset(resources[prefix + "minimap"], "astc")).convert("RGB").save(
        OUT / "minimap.webp", quality=94, method=4)
    chunks = {}
    older = []
    for path, spec in sorted(resources.items()):
        if not path.startswith(prefix + "chunks/ml_"):
            continue
        key = archive.asset(spec, "astc", allow_older=True)
        if not key:
            continue
        _, x, y = path.split("/")[-1].split("_")
        chunk_id = f"{x},{y}"
        if not key.endswith(f".{spec[1]}.astc"):
            older.append(chunk_id)
        target = f"map/{x}_{y}.webp"
        image = archive.image(key)
        image.convert("RGB").save(OUT / target, quality=87, method=3)
        chunks[chunk_id] = "/art/" + target
    return dict(id=100010, width=data["width"], height=data["height"], tileWidth=72,
                tileHeight=48, chunkSize=data["chunkWidth"], overview="/art/minimap.webp",
                chunks=chunks, olderRevisionChunks=older, walkRows=rows)


def build_actor(archive, resources, folder, name):
    spec = resources[folder + "/anim"]
    data = json.loads(archive.read(archive.asset(spec, "mjson")))
    actions = {}
    for action, animation in data["anim"].items():
        spec = resources.get(folder + "/" + action)
        key = archive.asset(spec, "astc") if spec else None
        if not key:
            continue
        image = archive.image(key)
        frames = []
        pieces = []
        offset_x = 0
        for frame in animation["frames"]:
            rect, offset = frame["rect"], frame["offset"]
            x, y, w, h = (rect[k] for k in ("x", "y", "w", "h"))
            packed_w, packed_h = (h, w) if frame.get("rotated") else (w, h)
            if x < 0 or y < 0 or x + packed_w > image.width or y + packed_h > image.height:
                raise ValueError(f"Frame outside {key}: {rect}")
            piece = image.crop((x, y, x + packed_w, y + packed_h))
            if frame.get("rotated"):
                piece = piece.transpose(Image.Transpose.ROTATE_90)
            pieces.append(piece)
            frames.append(dict(x=offset_x, y=0, w=w, h=h, dx=offset["x"], dy=offset["y"]))
            offset_x += w
        sheet = Image.new("RGBA", (offset_x, max(piece.height for piece in pieces)))
        for piece, frame in zip(pieces, frames):
            sheet.paste(piece, (frame["x"], 0))
        target = f"actors/{name}-{action}.png"
        sheet.save(OUT / target)
        actions[action] = dict(image="/art/" + target, interval=animation["interval"],
                               scaleX=data.get("sx", 1), scaleY=data.get("sy", 1), frames=frames)
    return actions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default = Path.home() / "Downloads/e0f8a323f8384c1a864c30d54fedfa996af8125171636.apk"
    parser.add_argument("--apk", type=Path, default=default if default.is_file() else None)
    args = parser.parse_args()
    (OUT / "map").mkdir(exist_ok=True, parents=True)
    (OUT / "actors").mkdir(exist_ok=True)
    with ExitStack() as stack:
        cache = stack.enter_context(ZipFile(ROOT / "gamecaches-209018.zip"))
        apk = stack.enter_context(ZipFile(args.apk)) if args.apk else None
        archive = Archive(cache, apk)
        scene = build_map(archive)
        resources = archive.bundle("anims")
        actors = {name: build_actor(archive, resources, folder, name) for name, folder in
                  (("male", "player/10001"), ("female", "player/10002"), ("guide", "npc/7"))}
        payload = dict(map=scene, actors=actors)
        (OUT / "scene.json").write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        print(f"Recovered {len(scene['chunks'])} map chunks and "
              f"{sum(len(actions) for actions in actors.values())} animation strips")


if __name__ == "__main__":
    main()

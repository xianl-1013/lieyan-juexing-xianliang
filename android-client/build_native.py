"""Rebuild the local Cocos APK from the already renamed, locally signed copy."""

import argparse
import base64
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile


def login_assets(main):
    # The recovered login bundle resolves these UUIDs against the on-device
    # main bundle. Include these entries under that same path in the APK.
    config = json.loads((main / "cc.config.f2812.json").read_bytes())
    images = ("192jQZuC9N66rc4w9XIpis", "ebzMVuJ5pEY6Su/0TlXHj1")
    packed_ids = ["9aiusCj1tJG5Xmmaghpe9w", *(u + "@6c48a" for u in images),
                  images[1] + "@f9941"]

    def full_uuid(value):
        compact, separator, subasset = value.partition("@")
        return str(UUID(hex=compact[:2] + base64.b64decode(compact[2:]).hex())) + separator + subasset

    assets = {}

    def install(key, body):
        path = "assets/main/" + key
        assets["assets/" + path] = body

    for uuid in packed_ids:
        slot = config["uuids"].index(uuid)
        pack, pos = next((p, ids.index(slot)) for p, ids in config["packs"].items() if slot in ids)
        data = json.loads(next((main / "import" / pack[:2]).glob(pack + ".*.json")).read_bytes())
        if isinstance(data, dict):
            if data["type"] != "cc.Texture2D":
                raise ValueError(f"Unexpected texture pack {pack}")
            base, mipmaps = data["data"][pos]
            obj = [1, 0, 0, [data["type"]], 0, [{"base": base, "mipmaps": mipmaps}], [0], 0, [], [], []]
        else:
            obj = data[:5] + data[5][pos]
        name = full_uuid(uuid)
        install(f"import/{name[:2]}/{name}.json", json.dumps(obj, separators=(",", ":")).encode())
    for uuid in images:
        name = full_uuid(uuid)
        for folder in ("import", "native"):
            file, = (main / folder / name[:2]).glob(name + ".*")
            install(f"{folder}/{name[:2]}/{name}{file.suffix}", file.read_bytes())
    return assets

def build(source, output, *, original_ui=False):
    sdk = Path(os.environ.get("ANDROID_HOME") or Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk")
    tools = sdk / "build-tools/35.0.0"
    work = Path(tempfile.mkdtemp(prefix="lyjx-native-"))
    if original_ui:
        main = Path(__file__).resolve().parents[1] / "MuMu-209018/hotupdate-asset/assets/main"
        extra = login_assets(main)
    else:
        script = Path(__file__).with_name("native-game.js").read_text("utf8")
        icons = Path(__file__).resolve().parents[1] / "local_server/art/ui"
    if source.resolve() == output.resolve():
        raise ValueError("Choose a separate output APK")
    entry = "assets/application.cea81.js"
    with ZipFile(source) as original, ZipFile(work / "unsigned.apk", "w") as archive:
        if entry not in original.namelist():
            raise ValueError("Missing Cocos 100588 application entry")
        for info in original.infolist():
            if info.filename.upper().startswith("META-INF/") and info.filename.upper().endswith(
                    (".SF", ".RSA", ".DSA", ".EC", "/MANIFEST.MF")):
                continue
            data = original.read(info)
            if original_ui and info.filename == "assets/src/cocos-js/_virtual_cc-a71769e7.js":
                # Use Cocos' existing missing-dependency path only for absent
                # cosmetic images. Keep root requests and other failures fatal.
                strict = b"!o.assetManager.force||i?(w(s.message,s.stack)"
                partial = (b"i||(!o.assetManager.force&&!(r.isNative&&"
                           b"/\\/remote\\/(?:guiimages|prefabs)\\/native\\//.test(r.url)&&"
                           b"/^(?:\\.astc|\\.png)$/.test(r.ext)&&/Not Found/i.test(s.message)))?"
                           b"(w(s.message,s.stack)")
                if data.count(strict) != 1:
                    raise ValueError("Unexpected Cocos dependency loader")
                data = data.replace(strict, partial)
            elif original_ui and info.filename == entry:
                # These two 209018 prefab components are absent in 100588.
                # Use the engine's MissingScript component. Its default fallback
                # is a plain Object, which breaks node destruction every frame.
                marker = b"onPostInitBase() {"
                if data.count(marker) != 1:
                    raise ValueError("Unexpected Cocos base initialization")
                data = data.replace(marker, marker + b"""
          const registry = cc.cclegacy.js;
          const missing = registry.getClassByName('cc.MissingScript');
          for (const id of ['dcf42kg4klCdpMkfqzw7rtx', 'e6e70Gl0VZMeqk8KcqejiHO']) {
            if (!registry.getClassById(id)) registry.setClassAlias(missing, id);
          }
""")
            elif info.filename == entry:
                app = data.decode("utf8")
                marker = "}).then(() => cc.game.run());"
                if app.count(marker) != 2:
                    raise ValueError("Unexpected Cocos bootstrap")
                app = app.replace("overrideSettings: {", 'overrideSettings: { launch: {launchScene: ""},', 1)
                local_start = "}).then(() => cc.game.run(() => startLocalGame(cc)));"
                data = (script + "\n" + app.replace(marker, local_start, 1)).encode("utf8")
            archive.writestr(info, data)
        if original_ui:
            for key, data in extra.items():
                if key in original.namelist():
                    raise ValueError(f"Asset already present in source APK: {key}")
                archive.writestr(key, data)
        else:
            for name in ("huichengshi", "suijishi", "20500001", "20500006", "20500011", "szch_1005010"):
                archive.write(icons / (name + ".png"), "assets/local-icons/" + name + ".png")
    subprocess.run([tools / "zipalign.exe", "-p", "4", work / "unsigned.apk", work / "aligned.apk"], check=True)
    signer = [shutil.which("java"), "-jar", tools / "lib/apksigner.jar"]
    key = Path.home() / ".android/lyjx-local-debug.p12"
    subprocess.run([*signer, "sign", "--ks", key, "--ks-pass", "pass:android", "--ks-key-alias",
                    "localclient", "--out", work / "signed.apk", work / "aligned.apk"], check=True)
    subprocess.run([*signer, "verify", work / "signed.apk"], check=True)
    shutil.copyfile(work / "signed.apk", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--original-ui", action="store_true", help="保留原始启动流程并补齐登录资源")
    args = parser.parse_args()
    build(args.source, args.output, original_ui=args.original_ui)

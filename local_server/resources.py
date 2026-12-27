"""Serve the recovered 209018 project and its indexed Cocos cache."""

import json
import mimetypes
import threading
from pathlib import Path
from zipfile import ZipFile


class Resources:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.hot = self.root / "hotupdate-asset"
        self.project = json.loads((self.hot / "project.manifest").read_bytes())
        self.bundle = (self.root / "remote/bundle.manifest").read_bytes()
        base = json.loads(self.bundle)["base_bundles"]["dirname"]
        self.base_prefix = f"/{base}/remote/"

        self.local_files = {
            file.relative_to(self.root).as_posix()
            for file in (self.root / "remote").rglob("*") if file.is_file()
        }
        self.cache = {}
        self.archive = None
        archive = self.root / "gamecaches-209018.zip"
        if archive.is_file():
            self.archive = ZipFile(archive)
            index = json.loads(self.archive.read("gamecaches/cacheList.json"))
            self.cache = {
                key: "gamecaches/" + info["url"]
                for key, info in index["files"].items()
                if key.startswith("remote/") and "?" not in key
            }
        self.lock = threading.Lock()

    def close(self):
        with self.lock:
            if self.archive is not None:
                self.archive.close()

    def _manifest(self, version_only: bool, base: str) -> bytes:
        data = {"version": self.project["version"]} if version_only else self.project.copy()
        data.update(
            packageUrl=base,
            remoteManifestUrl=base + "project.manifest",
            remoteVersionUrl=base + "version.manifest",
        )
        return json.dumps(data, separators=(",", ":")).encode()

    def get(self, path: str, base_url: str) -> tuple[bytes, str]:
        if not path.startswith("/") or any(part in ("", ".", "..") for part in path[1:].split("/")):
            raise FileNotFoundError(path)
        if any(char in path for char in ("\\", ":", "\x00")):
            raise FileNotFoundError(path)

        # NativeHotUpdate uses data/ under res_url. ResUtil addresses base
        # bundles two levels above res_url, using the manifest's dirname.
        if path.startswith(self.base_prefix):
            key = "remote/" + path.removeprefix(self.base_prefix)
        else:
            key = path[1:].removeprefix("2006/android/").removeprefix("data/")
        if key in ("project.manifest", "version.manifest"):
            base = base_url.rstrip("/") + path.removesuffix(key)
            return self._manifest(key == "version.manifest", base), "application/json"
        if key == "remote/bundle.manifest":
            return self.bundle, "application/json"

        if key in self.project["assets"]:
            directory = self.hot
        elif key in self.local_files or key in self.cache:
            directory = self.root
        else:
            raise FileNotFoundError(path)

        file = (directory / key).resolve()
        if not file.is_relative_to(directory):
            raise FileNotFoundError(path)
        if file.is_file():
            body = file.read_bytes()
        elif key in self.cache:
            with self.lock:
                try:
                    body = self.archive.read(self.cache[key])
                except KeyError:
                    raise FileNotFoundError(path) from None
        else:
            raise FileNotFoundError(path)
        mime = mimetypes.guess_type(key)[0] or "application/octet-stream"
        return body, mime

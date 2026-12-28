"""Save original, versioned Android art from the 209018 public update manifest."""

import argparse
import csv
import hashlib
import http.client
import json
import os
import re
import sqlite3
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path
from urllib.parse import urlsplit

from art_validation import verify_art, verify_response_md5
from ccon_art import fetch_ccon


ART_PATH = re.compile(
    r"/(?:2006/android|3)/remote/(anims|map2?|guiimages|prefabs|login)/(native|import)/"
    r"[a-f0-9]{2}/[a-f0-9-]{36}(?:@[a-f0-9]+)?\.[a-f0-9]{5}\.(astc|png|jpe?g|webp|mjson|json|atlas)"
)
PUBLIC_HOST = "res2.bdcemg.com"
PUBLIC_PREFIX = "/lyjx/update/resource/public"
SIZE_LIMIT = 64 * 1024 * 1024
local = threading.local()


class AssetHTTPError(Exception):
    def __init__(self, status, retry_after=None):
        self.status = status
        self.retry_after = retry_after
        super().__init__(f"HTTP {status}")


def request(path):
    client = getattr(local, "client", None)
    if client is None:
        client = local.client = http.client.HTTPConnection(PUBLIC_HOST, timeout=15)
    try:
        client.request("GET", PUBLIC_PREFIX + path, headers={"Accept-Encoding": "identity"})
        response = client.getresponse()
        if response.status != 200:
            # Drain short error pages so repeated missing WebPs can share a
            # connection. Closing on every 404 exhausts Windows client ports.
            if len(response.read(65537)) > 65536:
                client.close()
            raise AssetHTTPError(response.status, response.getheader("Retry-After"))
        length = response.getheader("Content-Length")
        if length is not None and int(length) > SIZE_LIMIT:
            raise ValueError("resource exceeds single-file limit")
        data = response.read(SIZE_LIMIT + 1)
        if len(data) > SIZE_LIMIT or (length is not None and len(data) != int(length)):
            raise OSError("incomplete or oversized response")
        verify_response_md5(response.headers, data)
        return data
    except AssetHTTPError:
        raise
    except Exception:
        client.close()
        raise


def destination_for(root, path):
    return root / "remote" / path.split("/remote/", 1)[1]


def publish(root, path, data):
    destination = destination_for(root, path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    pending = destination.with_name(f".{destination.name}.{os.getpid()}.{threading.get_ident()}.part")
    try:
        pending.write_bytes(data)
        os.replace(pending, destination)
    finally:
        pending.unlink(missing_ok=True)


def download(root, row):
    path, kind, bundle, conversions = row
    for attempt in range(4):
        try:
            body = request(path)
            if kind == "ccon-json":
                files = fetch_ccon(path, body, request)
                verification = "ccon-group-md5"
            else:
                verification = verify_art(path, body, allow_shared_revision=conversions)
                files = [(path, body)]
            for name, data in files:
                publish(root, name, data)
            return path, "saved", sum(len(data) for _, data in files), hashlib.sha256(body).hexdigest(), verification
        except AssetHTTPError as exc:
            if exc.status not in (408, 429, 500, 502, 503, 504):
                return path, f"http-{exc.status}", 0, "", str(exc)
            reason = str(exc)
            if exc.status == 429:
                delay = int(exc.retry_after) if str(exc.retry_after).isdigit() else 15
                time.sleep(delay)
        except (OSError, http.client.HTTPException) as exc:
            reason = type(exc).__name__ + ": " + str(exc)
        except (ValueError, KeyError) as exc:
            return path, "unverified", 0, "", str(exc)
        if attempt < 3:
            time.sleep(2 ** attempt)
    return path, "network-error", 0, "", reason


def selected_rows(report, include_fallback):
    rows = []
    seen = set()
    with report.open(encoding="utf-8-sig", newline="") as stream:
        for record in csv.DictReader(stream):
            path, kind = record["request_path"], record["kind"]
            if kind == "ccon-chunk":
                path = re.sub(r"(?:\.\d+)?\.bin$", ".json", path)
                kind = "ccon-json"
            if record["platform_layer"] not in ("Android", "Android-base") or not ART_PATH.fullmatch(path):
                continue
            if kind == "custom-device-fallback" and not include_fallback:
                continue
            bundle = record["bundle"]
            conversion = bundle in ("map", "map2", "anims") and path.endswith((".astc", ".webp"))
            if path not in seen:
                rows.append((path, kind, bundle, conversion))
                seen.add(path)
    return rows


def saved_intact(root, row, expected_sha, expected_size):
    path, kind = row[:2]
    try:
        data = destination_for(root, path).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected_sha:
            return False
        if kind == "ccon-json":
            group = fetch_ccon(path, data, lambda p: destination_for(root, p).read_bytes())
            return sum(len(body) for _, body in group) == expected_size
        return len(data) == expected_size
    except (FileNotFoundError, ValueError, KeyError):
        return False


def pending_rows(rows, existing, root, retry, retry_unverified):
    for row in rows:
        prior = existing.get(row[0])
        if prior is None:
            yield row
            continue
        status, sha, size = prior
        if status == "saved" and not saved_intact(root, row, sha, size):
            yield row
        elif (retry and status == "network-error") or (retry_unverified and status == "unverified"):
            yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-assets", type=Path, required=True)
    parser.add_argument("--missing", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--priority", type=Path)
    parser.add_argument("--workers", type=int, default=16, choices=range(1, 65), metavar="1..64")
    parser.add_argument("--include-fallback", action="store_true")
    parser.add_argument("--retry", action="store_true", help="retry transient network errors")
    parser.add_argument("--retry-unverified", action="store_true", help="recheck previously rejected formats")
    args = parser.parse_args()
    root = args.native_assets.resolve()
    manifest = json.loads((root / "hotupdate-asset/project.manifest").read_bytes())
    origin = urlsplit(manifest["packageUrl"])
    if (manifest["version"] != "1.0.209018.1022" or origin.hostname != PUBLIC_HOST or
            origin.path != PUBLIC_PREFIX + "/2006/android/data/"):
        parser.error("incorrect 209018 manifest or update origin")
    rows = selected_rows(args.missing, args.include_fallback)
    priority = set(args.priority.read_text(encoding="utf-8-sig").splitlines()) if args.priority else set()
    rows.sort(key=lambda row: (row[0] not in priority, row[1] == "custom-device-fallback",
                               row[2] not in ("guiimages", "login", "prefabs")))
    db = sqlite3.connect(args.ledger)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS results(path TEXT PRIMARY KEY, status TEXT, bytes INTEGER, sha256 TEXT, detail TEXT)")
    existing = {path: (status, sha, size) for path, status, sha, size in
                db.execute("SELECT path,status,sha256,bytes FROM results")}
    queue = pending_rows(rows, existing, root, args.retry, args.retry_unverified)
    tally = Counter()
    total = 0
    last_report = time.monotonic()
    try:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            pending = set()
            def submit():
                row = next(queue, None)
                if row is not None:
                    pending.add(pool.submit(download, root, row))
            for _ in range(args.workers * 2):
                submit()
            while pending:
                finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                for result in finished:
                    values = result.result()
                    db.execute("INSERT OR REPLACE INTO results VALUES(?,?,?,?,?)", values)
                    tally[values[1]] += 1
                    total += values[2]
                    submit()
                if time.monotonic() - last_report >= 5:
                    db.commit()
                    print(json.dumps(dict(eligible=len(rows), status=tally, bytes=total)), flush=True)
                    last_report = time.monotonic()
    finally:
        db.commit()
        print("ledger", db.execute("SELECT status,count(*),sum(bytes) FROM results GROUP BY status").fetchall(), flush=True)
        db.close()


if __name__ == "__main__":
    main()

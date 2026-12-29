"""Restore the versioned 209018 foundation without falling back to base assets."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import urllib.request
import zipfile

PROJECT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def safe_target(root, name):
    relative = PurePosixPath(name.replace('\\', '/'))
    if relative.is_absolute() or '..' in relative.parts or any(':' in p for p in relative.parts):
        raise ValueError('Unsafe archive path: ' + name)
    result = (root / str(relative)).resolve()
    if result == root or not result.is_relative_to(root):
        raise ValueError('Unsafe output path: ' + name)
    return result


def extract(archive, root):
    with zipfile.ZipFile(archive) as source:
        for entry in source.infolist():
            if entry.is_dir():
                continue
            if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError('Archive symlink refused: ' + entry.filename)
            target = safe_target(root, entry.filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            # Published resource paths are replaced only by verified archive bytes.
            with source.open(entry) as incoming, target.open('wb') as outgoing:
                shutil.copyfileobj(incoming, outgoing, 1024 * 1024)


def acquire(item, cache, download):
    target = cache / item['name']
    if target.is_file() and target.stat().st_size == item['size'] and digest(target) == item['sha256']:
        return target
    if not download:
        raise FileNotFoundError('Missing/damaged archive: ' + str(target))
    if target.exists():
        raise ValueError('Existing archive has different bytes; preserve it elsewhere first: ' + str(target))
    if not item['url'].startswith('https://github.com/xianl-1013/lieyan-juexing-xianliang/releases/download/'):
        raise ValueError('Unexpected asset source')
    part = target.with_name(target.name + '.partial')
    print('Downloading', item['name'], flush=True)
    request = urllib.request.Request(item['url'], headers={'User-Agent': 'Xianliang-Foundation-Restore'})
    with urllib.request.urlopen(request, timeout=120) as response, part.open('wb') as output:
        shutil.copyfileobj(response, output, 1024 * 1024)
    if part.stat().st_size != item['size'] or digest(part) != item['sha256']:
        raise ValueError('Download checksum mismatch: ' + item['name'])
    os.replace(part, target)
    return target


def restore_art(root, cache):
    remote = root / 'MuMu-209018/remote'
    index = root / '209018-art-files.csv'
    verified = {}
    count = 0
    with index.open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            source = safe_target(remote, row['stored_path'])
            target = safe_target(remote, row['path'])
            expected = row['sha256']
            if source not in verified:
                if not source.is_file() or digest(source) != expected:
                    raise ValueError('Missing/damaged stored art: ' + str(source))
                verified[source] = expected
            if verified[source] != expected:
                raise ValueError('Conflicting art manifest digest')
            if target != source:
                if target.exists():
                    if digest(target) != expected:
                        raise ValueError('Conflicting restored art: ' + str(target))
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        target.hardlink_to(source)
                    except OSError:
                        shutil.copyfile(source, target)
                        if digest(target) != expected:
                            raise ValueError('Art copy checksum mismatch')
            count += 1
    return {'files': count, 'stored_files_verified': len(verified), 'verification': 'sha256'}


def verify(root, manifest):
    required = [(manifest['cache']['target'], manifest['cache']['sha256']),
                ('MuMu-209018/hotupdate-asset/assets/main/index.f2812.js', manifest['main_script_sha256'])]
    apk = next(x for x in manifest['assets'] if x['role'] == 'apk')
    required.append((apk['target'], apk['sha256']))
    for name, expected in required:
        path = root / name
        if not path.is_file() or digest(path) != expected:
            raise ValueError('Missing/damaged foundation file: ' + name)
    startup = root / 'MuMu-209018/hotupdate-asset'
    project = json.loads((startup / 'project.manifest').read_text(encoding='utf-8'))
    if project['version'] != manifest['resource_version']:
        raise ValueError('Runtime version mismatch')
    checked = 0
    for name, entry in project['assets'].items():
        p = safe_target(startup, name)
        if not p.is_file() or p.stat().st_size != entry['size']:
            raise ValueError('Missing/damaged startup file: ' + name)
        with p.open('rb') as stream:
            actual = hashlib.file_digest(stream, 'md5').hexdigest()
        if actual != entry['md5']:
            raise ValueError('Startup checksum mismatch: ' + name)
        checked += 1
    art = restore_art(root, None)
    if art['files'] != manifest['art_paths']:
        raise ValueError('Art manifest path count mismatch')
    report = {'resource_version': project['version'], 'protocol_version': manifest['protocol_version'],
              'startup_files_verified': checked, **art,
              'known_missing_android_keys': manifest['known_missing_android_keys'],
              'note': 'Published foundation verified; original full-platform manifest still has documented gaps.'}
    output = root / 'MuMu-209018/offline-restored/foundation-verify.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=PROJECT)
    parser.add_argument('--manifest', type=Path, default=PROJECT / 'releases/209018-handoff-20261229.json')
    parser.add_argument('--cache-dir', type=Path)
    parser.add_argument('--download', action='store_true', help='Download missing archives from listed GitHub Releases')
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()
    root = args.project.resolve()
    root.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    if args.verify_only:
        verify(root, manifest)
        return
    cache = (args.cache_dir or root / '.downloads/209018').resolve()
    cache.mkdir(parents=True, exist_ok=True)
    items = manifest['assets']
    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(lambda item: acquire(item, cache, args.download), items))
    located = {item['name']: path for item, path in zip(items, paths)}
    for item in items:
        path = located[item['name']]
        if item['role'] in ('runtime', 'art', 'art-restore'):
            print('Extracting', item['name'], flush=True)
            extract(path, root)
        elif item['role'] == 'apk':
            target = root / item['target']
            if not target.exists():
                shutil.copyfile(path, target)
            elif digest(target) != item['sha256']:
                raise ValueError('Existing APK differs; preserve it elsewhere first')
    cache_info = manifest['cache']
    cache_target = root / cache_info['target']
    if not cache_target.exists() or digest(cache_target) != cache_info['sha256']:
        partial = cache_target.with_name(cache_target.name + '.restoring')
        partial.parent.mkdir(parents=True, exist_ok=True)
        transport = cache / 'joined-cache-transport.bin'
        with transport.open('wb') as output:
            for item in sorted((x for x in items if x['role'] == 'cache-part'), key=lambda x:x['order']):
                with located[item['name']].open('rb') as incoming:
                    shutil.copyfileobj(incoming, output, 1024 * 1024)
        opener = gzip.open if cache_info.get('transport_compression') == 'gzip' else open
        with opener(transport, 'rb') as incoming, partial.open('wb') as output:
            shutil.copyfileobj(incoming, output, 1024 * 1024)
        if partial.stat().st_size != cache_info['size'] or digest(partial) != cache_info['sha256']:
            raise ValueError('Joined cache checksum mismatch')
        os.replace(partial, cache_target)
    verify(root, manifest)


if __name__ == '__main__':
    main()

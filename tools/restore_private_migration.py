"""Decrypt an authorized private migration with a separately transferred Fernet key."""
import argparse
import getpass
import io
import json
from pathlib import Path
import sqlite3
import zipfile
from cryptography.fernet import Fernet
from restore_foundation import acquire, safe_target

ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--project',type=Path,default=ROOT)
parser.add_argument('--manifest',type=Path,default=ROOT/'releases/209018-handoff-20261229.json')
parser.add_argument('--archive',type=Path)
parser.add_argument('--key-file',type=Path,help='Key transferred separately; never commit it')
parser.add_argument('--download',action='store_true')
args=parser.parse_args()
root=args.project.resolve();root.mkdir(parents=True,exist_ok=True)
manifest=json.loads(args.manifest.read_text(encoding='utf-8'))
cache=root/'.downloads/209018';cache.mkdir(parents=True,exist_ok=True)
item=manifest['private_migration']
path=args.archive or acquire(item,cache,args.download)
from restore_foundation import digest
if path.stat().st_size!=item['size'] or digest(path)!=item['sha256']:
    raise ValueError('Encrypted archive digest mismatch')
key=args.key_file.read_bytes().strip() if args.key_file else getpass.getpass('Migration key: ').strip().encode()
decoded=Fernet(key).decrypt(path.read_bytes())
with zipfile.ZipFile(io.BytesIO(decoded)) as archive:
    entries=[]
    for entry in archive.infolist():
        if entry.is_dir():continue
        name=entry.filename
        if not(name.startswith('local_server/data/') or name.startswith('private-captures/') or name=='migration-info.json'):
            raise ValueError('Unexpected migration path')
        if name.startswith('private-captures/') or name=='migration-info.json':
            name='local_server/data/migration-evidence/'+name
        target=safe_target(root,name)
        if target.exists():raise ValueError('Refusing to overwrite existing state: '+str(target))
        entries.append((entry,target))
    for entry,target in entries:
        target.parent.mkdir(parents=True,exist_ok=True)
        with archive.open(entry) as incoming,target.open('xb') as output:
            import shutil
            shutil.copyfileobj(incoming,output,1024*1024)
for name in ('local_server/data/world.sqlite3','local_server/data/admin/admin.sqlite3'):
    with sqlite3.connect((root/name).as_uri()+'?mode=ro',uri=True) as db:
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Restored SQLite integrity failed')
print('Private migration restored and SQLite integrity verified. Admin sessions were not migrated.')

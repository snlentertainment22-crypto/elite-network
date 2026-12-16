"""Private local hosted-game drafts, separate from the Network schedule.
No HTTP routes, publishing or question-bank writes. Standard library only.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, sqlite3, tempfile
from pathlib import Path
from datetime import datetime, timezone

PROJECT = Path(__file__).resolve().parent.parent
DEFAULT_DB = PROJECT / 'game_builder' / 'question_bank.sqlite3'
SLOTS = [f'R{r}Q{q}' for r in range(1,5) for q in range(1,7)]
HEX = re.compile(r'[0-9a-fA-F]+\Z')
SHA = re.compile(r'[0-9a-f]{64}\Z')

def digest(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def require(ok, msg):
    if not ok: raise ValueError(msg)

def load_review(folder):
    folder = Path(folder).resolve(strict=True)
    manifest = folder / 'hosted_media_review.json'
    require(manifest.is_file() and manifest.stat().st_size <= 32*1024*1024, 'Missing or oversized 49C manifest')
    raw = manifest.read_bytes(); data = json.loads(raw)
    require(isinstance(data,dict) and isinstance(data.get('status'),str) and data['status'].startswith('PRIVATE REVIEW ONLY'), 'Expected private 49C review')
    require(isinstance(data.get('source_sha256'),str) and SHA.fullmatch(data['source_sha256']), 'Missing QX fingerprint')
    slots=data['slots']; slides=data['slides']; assets=data['assets']
    require([s['slot'] for s in slots]==SLOTS,'Invalid 24-slot sequence')
    require(data['slide_count']==len(slides) and [s['slide'] for s in slides]==list(range(1,len(slides)+1)), 'Invalid slide sequence')
    require(0<len(assets)<=1000,'Invalid asset count')
    referenced=set(); role_ids=set()
    for s in slots:
        require(s['category'] and s['question'],'Missing category or question')
        for role,idx in s['slides'].items():
            require(type(idx) is int and 1<=idx<=len(slides) and idx not in role_ids,'Invalid slide role mapping')
            require(slides[idx-1]['slot']==s['slot'] and slides[idx-1]['role']==role,'Slide role mismatch'); role_ids.add(idx)
        if s['slot']=='R4Q6':
            require(bool(s.get('accepted_answers')) and 'typed_submission' in s['slides'],'Missing typed final')
        else:
            choices=s['choices']; matches=[c for c in choices if chr(64+c['number'])==s['correct_letter']]
            require(len(choices)>=2 and len(matches)==1 and matches[0]['text']==s['correct_answer'],'Invalid answer mapping')
    def refs(x):
        if isinstance(x,dict):
            if 'stream' in x and 'file' in x:
                n=x['stream']; require(n in assets and x['file']==assets[n]['file'],'Unresolved asset reference'); referenced.add(n)
            for v in x.values(): refs(v)
        elif isinstance(x,list):
            for v in x: refs(v)
    refs(slides)
    require(set(assets)-referenced==set(data.get('unreferenced_media',[])), 'Asset reference inventory mismatch')
    media=folder/'media'; require(media.is_dir() and not media.is_symlink(),'Missing or linked media folder')
    for n,a in assets.items():
        require(HEX.fullmatch(n) and a['type'] in ('jpg','png','mp3','mp4') and a['file']==f'media/{n}.{a["type"]}', 'Unsafe asset name')
        require(type(a['size']) is int and a['size']>0 and isinstance(a['sha256'],str) and SHA.fullmatch(a['sha256']), 'Invalid asset metadata')
        path=folder/a['file']; require(path.is_file() and not path.is_symlink() and path.stat().st_size==a['size'] and digest(path)==a['sha256'],f'Media integrity failure: {n}')
    return data,raw

def db_connection(db):
    db=Path(db).resolve(strict=True)
    require(db.is_file(),'Existing local Builder database required')
    conn=sqlite3.connect(str(db),timeout=30)
    conn.row_factory=sqlite3.Row
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {'questions','games','game_questions','question_usage'}<=tables:
        conn.close(); raise ValueError('Not an initialized Elite Game Builder database')
    return conn

# Original containers are immutable private inputs for future round-trip export.
# Never expose them via media routes or replace a different source.
ORIGINAL_NAME = 'original.qx'

def verify_original(path, expected):
    path=Path(path)
    require(path.is_file() and not path.is_symlink(), 'Original QX missing or linked')
    require(8 <= path.stat().st_size <= 512*1024**2, 'Invalid original QX size')
    with path.open('rb') as f:
        require(f.read(8)==bytes.fromhex('D0CF11E0A1B11AE1'), 'Invalid original QX container')
    require(digest(path)==expected, 'Original QX fingerprint mismatch')
    return path

def retain_original(source, directory, expected):
    source=verify_original(source,expected)
    dest=directory/ORIGINAL_NAME
    if dest.exists() or dest.is_symlink():
        verify_original(dest,expected)
        return False
    require(shutil.disk_usage(directory).free>=source.stat().st_size+128*1024**2,
            'Insufficient storage to retain original QX')
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=directory,prefix='.original-qx-',delete=False) as f:
            tmp=Path(f.name)
            with source.open('rb') as src: shutil.copyfileobj(src,f,1024*1024)
            f.flush();os.fsync(f.fileno())
        verify_original(tmp,expected)
        # Existing import transaction serializes writes for this draft.
        require(not dest.exists() and not dest.is_symlink(), 'Original QX destination conflict')
        os.replace(tmp,dest)
        return True
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)

def import_review(folder, db, private_root, original_qx=None):
    folder=Path(folder).resolve(strict=True); data,raw=load_review(folder)
    db=Path(db).resolve(strict=True); private_root=Path(private_root).resolve()
    if private_root.is_relative_to(PROJECT.resolve()):
        # Configured persistent disk may be mounted within the repo, but never in a served directory.
        from .builder_scope import current
        require(current() is not None and private_root==current()/'hosted-media' and not any(private_root.is_relative_to(PROJECT/x) for x in ('assets','web','game_builder')),'Private media must be outside served directories')
    key='hosted-'+hashlib.sha256(raw).hexdigest()
    target=private_root/key
    private_root.mkdir(parents=True,exist_ok=True)
    conn=db_connection(db); staged=None; created=False; original_added=False
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('''CREATE TABLE IF NOT EXISTS hosted_game_drafts (
          draft_key TEXT PRIMARY KEY, title TEXT NOT NULL, source_sha256 TEXT NOT NULL,
          manifest_json TEXT NOT NULL, asset_directory TEXT NOT NULL,
          status TEXT NOT NULL CHECK(status='PRIVATE_DRAFT'), created_at TEXT NOT NULL)''')
        existing=conn.execute('SELECT * FROM hosted_game_drafts WHERE draft_key=?',(key,)).fetchone()
        if existing:
            require(Path(existing['asset_directory'])==target and existing['manifest_json']==raw.decode('utf8'),'Existing draft conflict')
        if target.exists():
            require(not target.is_symlink() and target.is_dir() and not (target/'media').is_symlink(),'Unsafe existing private directory')
            for a in data['assets'].values():
                dest=target/a['file']; require(dest.is_file() and not dest.is_symlink() and dest.stat().st_size==a['size'] and digest(dest)==a['sha256'],'Stored media integrity failure')
        else:
            require(not existing,'Existing draft media missing')
            staged=Path(tempfile.mkdtemp(prefix='.import-',dir=private_root)); (staged/'media').mkdir()
            for a in data['assets'].values():
                dest=staged/a['file']; shutil.copyfile(folder/a['file'],dest)
                require(dest.stat().st_size==a['size'] and digest(dest)==a['sha256'],'Copied asset integrity failure')
            staged.rename(target); staged=None; created=True
        if original_qx is not None:
            original_added=retain_original(original_qx,target,data['source_sha256'])
        if not existing:
            conn.execute('INSERT INTO hosted_game_drafts VALUES (?,?,?,?,?,?,?)', (key,Path(data['source_file']).stem,data['source_sha256'],raw.decode('utf8'),str(target),'PRIVATE_DRAFT',datetime.now(timezone.utc).isoformat()))
        conn.commit()
        return {'draft_key':key,'title':Path(data['source_file']).stem,'slides':len(data['slides']),'slots':len(data['slots']),'assets':len(data['assets']),'status':'PRIVATE_DRAFT','already_exists':bool(existing),'asset_directory':str(target)}
    except BaseException:
        conn.rollback()
        if created: shutil.rmtree(target)
        elif original_added: (target/ORIGINAL_NAME).unlink(missing_ok=True)
        raise
    finally:
        if staged: shutil.rmtree(staged)
        conn.close()

def list_hosted_drafts(db):
    conn=db_connection(db)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hosted_game_drafts'").fetchone():return []
        return [dict(r) for r in conn.execute('SELECT draft_key,title,source_sha256,status,created_at FROM hosted_game_drafts ORDER BY created_at DESC')]
    finally:conn.close()

def load_hosted_draft(db,key):
    conn=db_connection(db)
    try:
        row=conn.execute('SELECT * FROM hosted_game_drafts WHERE draft_key=?',(key,)).fetchone()
        if row is None:raise ValueError('Hosted draft not found')
        result=dict(row);result['manifest']=json.loads(result.pop('manifest_json'));return result
    finally:conn.close()

def main():
    p=argparse.ArgumentParser();p.add_argument('--review',type=Path);p.add_argument('--database',type=Path);p.add_argument('--list',action='store_true');a=p.parse_args()
    db=a.database or Path(os.environ.get('ELITE_NETWORK_DB_PATH',str(DEFAULT_DB)))
    # This CLI is a local-only import, refuse paths outside the local project by default.
    require(db.resolve().is_relative_to(PROJECT.resolve()) or a.database is not None,'Nondefault database location: explicitly specify --database after verifying it is local')
    print('Local Builder database:',db.resolve())
    if a.list:print(json.dumps(list_hosted_drafts(db),indent=2));return
    if a.review is None:p.error('--review required')
    private_root=PROJECT.parent/(PROJECT.name+' - Private Hosted Media')
    load_review(a.review)  # Validate all inputs before backing up or writing.
    backup_dir=private_root/'database_backups'; backup_dir.mkdir(parents=True,exist_ok=True)
    backup=backup_dir/('question_bank.before-step49d-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'.sqlite3')
    with db_connection(db) as source:
        with sqlite3.connect(str(backup)) as dest: source.backup(dest)
    source.close()
    print('Database backup:',backup)
    result=import_review(a.review,db,private_root)
    print(json.dumps(result,indent=2));print('PASS: private hosted draft stored; no Network game, master question or schedule rows changed. Not published.')
if __name__=='__main__':main()

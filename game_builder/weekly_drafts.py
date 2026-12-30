"""Private, owner-scoped weekly snapshots. No live game or question bank writes."""
import hashlib, json, os, re, secrets, shutil, struct, tempfile, time, threading
from pathlib import Path
from http import HTTPStatus as S
from . import remote_builder as remote
from . import sheet_qx_export as sheet
from . import weekly_media as wm

MIB=1024**2
MAX_META=2*MIB
MAX_TOTAL=384*MIB
ID=re.compile(r'[a-f0-9]{32}\Z')
REV=re.compile(r'[a-f0-9]{32}\Z')
LOCKS=[threading.Lock() for _ in range(64)]
def owner_lock(folder):return LOCKS[int(folder.name[:8],16)%len(LOCKS)]
MEDIA_SLOTS=set(sheet.SLOTS)-{'R3Q2','R3Q4','R4Q2','R4Q5','R4Q6'}


def owner_root(root,h):
    with remote.AUTH_LOCK:
        session=remote.SESSIONS.get(remote.session_id(h))
        if not session or len(session)!=3 or not remote.valid_identity(session):
            raise ValueError('Sign in with your individual staff account to save private weekly drafts.')
        owner=hashlib.sha256(session[2].encode()).hexdigest()
    base=root/'weekly-drafts-v1'
    folder=base/owner
    for p in (base,folder):
        if p.is_symlink():raise ValueError('Invalid private draft directory')
        p.mkdir(mode=0o700,exist_ok=True)
        if not p.is_dir():raise ValueError('Invalid private draft directory')
    return folder


def target(folder,ident):
    if not isinstance(ident,str) or not ID.fullmatch(ident):raise ValueError('Invalid weekly draft ID')
    p=folder/(ident+'.draft')
    if p.is_symlink() or (p.exists() and not p.is_file()):raise ValueError('Invalid weekly draft file')
    return p


def validate(data,body_bytes):
    if not isinstance(data,dict) or set(data)!={'rows','name','index','autofit','completed','skipped','songs','ideas','media'}:raise ValueError('Invalid weekly snapshot')
    def string(x,n):return isinstance(x,str) and len(x)<=n and '\x00' not in x
    rows=data['rows']
    if not isinstance(rows,list) or len(rows)!=24 or [r.get('slot') if isinstance(r,dict) else None for r in rows]!=sheet.SLOTS:raise ValueError('Invalid draft positions')
    for r in rows:
        if not all(string(r.get(k),n) for k,n in [('category',500),('question',3000),('notes',12000),('roulette_hint',2000),('correct',1000)]):raise ValueError('Invalid draft text')
        if 'include_source' in r and type(r['include_source']) is not bool:raise ValueError('Invalid source option')
        if 'source_url' in r and not string(r['source_url'],2000):raise ValueError('Invalid source text')
        if not isinstance(r.get('answers'),list) or len(r['answers'])!=6 or not all(string(x,1000) for x in r['answers']) or type(r.get('correct_index')) is not int or not -1<=r['correct_index']<=5 or type(r.get('special')) is not bool:raise ValueError('Invalid draft answers')
    if not string(data['name'],150) or type(data['index']) is not int or not 0<=data['index']<24 or type(data['autofit']) is not bool:raise ValueError('Invalid draft settings')
    for k,allowed in [('completed',set(sheet.SLOTS)),('skipped',MEDIA_SLOTS)]:
        a=data[k]
        if not isinstance(a,list) or len(a)>24 or any(not isinstance(x,str) or x not in allowed for x in a) or len(set(a))!=len(a):raise ValueError('Invalid draft completion state')
    for k in ('songs','ideas'):
        a=data[k]
        if not isinstance(a,dict) or not set(a)<=set(sheet.SLOTS):raise ValueError('Invalid research state')
        for v in a.values():
            if not isinstance(v,list) or len(v)>3 or any(not isinstance(x,dict) or any(not string(t,8000) for t in x.values()) for x in v):raise ValueError('Invalid research ideas')
    media=data['media'];seen=set();music=0;total=0
    if not isinstance(media,list) or len(media)>50:raise ValueError('Invalid media inventory')
    for a in media:
        if not isinstance(a,dict) or set(a)!={'slot','kind','size','name','type','info'}:raise ValueError('Invalid media record')
        slot,kind,size=a['slot'],a['kind'],a['size']
        if not isinstance(slot,str) or (slot not in MEDIA_SLOTS and not (slot=='R4Q6' and kind in ('music','roulette')) and not (slot in wm.SPECIAL_MUSIC and kind=='music') and not (slot in wm.SPECIAL_PICTURES and kind=='picture') and not (slot=='R3Q2' and kind=='movie')) or kind not in ('picture','music','roulette','movie') or (kind=='movie' and slot!='R3Q2') or (kind=='roulette' and slot not in wm.ROULETTE_SLOTS and slot!='R4Q6') or (slot,kind) in seen or type(size) is not int or not 0<size<=(32*MIB if kind in ('music','roulette') else wm.MAX_MOVIE if kind=='movie' else 10*MIB):raise ValueError('Invalid draft media size or position')
        if not string(a['name'],500) or not isinstance(a['info'],dict) or any(not string(v,8000) for v in a['info'].values()):raise ValueError('Invalid media metadata')
        if kind in ('music','roulette'):
            if a['type'] not in ('','audio/mpeg','audio/mp3','application/octet-stream') or size<4096:raise ValueError('Invalid draft MP3')
            music+=size
        elif kind=='movie':
            if a['type']!='video/mp4' or size<4096:raise ValueError('Invalid draft MP4')
        elif a['type'] not in ('image/png','image/jpeg','image/webp'):raise ValueError('Invalid draft image')
        seen.add((slot,kind));total+=size
    if music>wm.MAX_MUSIC or total!=body_bytes:raise ValueError('Invalid draft media length')


def read_header(p):
    with p.open('rb') as f:
        head=f.read(36)
        if len(head)!=36:raise ValueError('Damaged weekly draft')
        n=struct.unpack('>I',head[:4])[0];rev=head[4:].decode('ascii')
        if not 0<n<=MAX_META or not REV.fullmatch(rev):raise ValueError('Invalid weekly draft header')
        raw=f.read(n)
        if len(raw)!=n:raise ValueError('Incomplete weekly draft')
        data=json.loads(raw);validate(data,p.stat().st_size-36-n)
        return rev,n,data


def check_revision(p,rev):
    if p.exists():
        if not rev or read_header(p)[0]!=rev:raise ValueError('Draft changed in another window. Reload the saved version before editing.')
    elif rev:raise ValueError('Saved draft was removed. Reopen or import the sheet.')


def save(h,folder):
    if h.headers.get('Content-Type')!='application/octet-stream':raise ValueError('Binary snapshot required')
    n=remote.body_length(h,MAX_TOTAL);m=int(h.headers.get('X-Elite-Row-Bytes','0'))
    if not 0<m<=min(n,MAX_META):raise ValueError('Invalid draft metadata size')
    p=target(folder,h.headers.get('X-Elite-Draft-ID',''));expected=h.headers.get('X-Elite-Draft-Revision','')
    raw=sheet.read_exact(h,m);data=json.loads(raw);validate(data,n-m)
    with owner_lock(folder):
        check_revision(p,expected)
        if not p.exists() and len(list(folder.glob('*.draft')))>=4:raise ValueError('Four weekly drafts per staff member maximum. Delete an unused draft first.')
        if shutil.disk_usage(folder).free<n+remote.RESERVE:raise ValueError('Insufficient private storage for safe draft saving')
        rev=secrets.token_hex(16);temp=None
        try:
            with tempfile.NamedTemporaryFile(dir=folder,prefix='.save-',delete=False) as f:
                temp=Path(f.name);f.write(struct.pack('>I',m)+rev.encode('ascii')+raw)
                sheet.read_exact(h,n-m,f);f.flush();os.fsync(f.fileno())
            os.replace(temp,p)
        finally:
            if temp is not None:temp.unlink(missing_ok=True)
    return h._send_json({'ok':True,'id':p.stem,'revision':rev,'bytes':p.stat().st_size})


def respond(h,root,action,query):
    folder=owner_root(root,h)
    if h.command=='GET' and action=='list':
        items=[]
        with owner_lock(folder):
            for p in folder.glob('*.draft'):
                if p.is_symlink() or not ID.fullmatch(p.stem):continue
                try:rev,_,data=read_header(p)
                except (ValueError,OSError,TypeError,KeyError):continue
                items.append({'id':p.stem,'revision':rev,'name':data['name'],'bytes':p.stat().st_size,'modified':p.stat().st_mtime})
        return h._send_json({'ok':True,'drafts':sorted(items,key=lambda v:v['modified'],reverse=True)})
    if h.command=='GET' and action=='load':
        p=target(folder,query.get('id',[''])[0])
        with owner_lock(folder):
            if not p.exists():raise ValueError('Weekly draft not found')
            read_header(p)
            with p.open('rb') as f:
                h.send_response(S.OK);h.send_header('Content-Type','application/octet-stream');h.send_header('Content-Length',str(p.stat().st_size));h.send_header('Cache-Control','no-store');h.end_headers();shutil.copyfileobj(f,h.wfile,MIB)
        return
    if h.command=='POST' and action=='save':return save(h,folder)
    if h.command=='POST' and action=='delete':
        data=remote.json_body(h,4096)
        p=target(folder,data.get('id'));rev=data.get('revision')
        if not isinstance(rev,str) or not REV.fullmatch(rev):raise ValueError('A saved revision is required for deletion')
        with owner_lock(folder):
            if not p.exists():raise ValueError('Weekly draft not found')
            check_revision(p,rev);size=p.stat().st_size;p.unlink()
        return h._send_json({'ok':True,'bytes_removed':size})
    return remote.fail(h,'Unknown weekly draft operation',S.NOT_FOUND)

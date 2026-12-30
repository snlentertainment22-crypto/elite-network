"""Opt-in, authenticated access to the real Builder, isolated from live scheduling.
No public publishing, no public registration, no production DB writes.
"""
import os, json, re, time, secrets, hashlib, threading, tempfile, shutil, sqlite3, subprocess, sys
from pathlib import Path
from contextlib import closing
from http import HTTPStatus as S
from http.cookies import SimpleCookie, CookieError
from urllib.parse import parse_qs, quote
from . import builder_scope as scope, question_bank as bank, staff_accounts
from . import weekly_media as wm

BASE='/api/admin/game-builder'
PAGES=('/game-builder','/admin/game-builder')
COOKIE='__Host-elite_builder'
AUTH_LOCK=threading.Lock(); STORAGE_LOCK=threading.Lock(); HEAVY=threading.Lock(); WRITE=threading.Lock()
SESSIONS={}; ATTEMPTS=[]
PROJECT=Path(__file__).resolve().parent.parent
MAX_QX=300*1024**2; RESERVE=128*1024**2

def matches(path):return path in PAGES or path==BASE or path.startswith(BASE+'/')
def public_server(h):return bool(os.environ.get('RENDER') or os.environ.get('RENDER_SERVICE_ID') or os.environ.get('ELITE_HEADLESS')=='1' or h._elite_device_mode())
def configured():return os.environ.get('ELITE_BUILDER_ONLINE')=='1' and len(os.environ.get('ELITE_BUILDER_ACCESS_KEY',''))>=32 and bool(os.environ.get('ELITE_BUILDER_PRIVATE_ROOT'))
def host_ok(h):return h.headers.get('Host','').lower()=='play.elitetrivia.net'
def origin_ok(h):return host_ok(h) and h.headers.get('Origin','')=='https://play.elitetrivia.net' and h.headers.get('Sec-Fetch-Site','') in ('','same-origin')
def key():return os.environ.get('ELITE_BUILDER_ACCESS_KEY','')
def digest(v):return hashlib.sha256(v.encode()).hexdigest()
def session_id(h):
    try:
        c=SimpleCookie(h.headers.get('Cookie','')).get(COOKIE);v=c.value if c else ''
    except (CookieError,ValueError):return None
    return digest(v) if re.fullmatch(r'[A-Za-z0-9_-]{43}',v) else None

def authenticated(h):
    if not configured() or not host_ok(h):return False
    if h.headers.get('Sec-Fetch-Site','') not in ('','none','same-origin'):return False
    if h.headers.get('Origin') and not origin_ok(h):return False
    if h.command=='POST' and not origin_ok(h):return False
    sid=session_id(h)
    with AUTH_LOCK:
        v=SESSIONS.get(sid)
        if not v:return False
        if v[0]<time.monotonic() or not valid_identity(v):
            SESSIONS.pop(sid,None);return False
        return True

def valid_identity(v):
    try:
        accounts=staff_accounts.load()
        if len(v)==2:return accounts is None and secrets.compare_digest(v[1],digest(key()))
        record=(accounts or {}).get(v[2])
        return bool(record and secrets.compare_digest(v[1],staff_accounts.revision(record)))
    except (ValueError, OSError, KeyError, TypeError):return False

def fail(h,message,status=S.FORBIDDEN):
    h.close_connection=True
    return h._send_json({'ok':False,'error':message},status)

def cookie(h,value,age):
    h.send_response(S.OK);h.send_header('Content-Type','application/json');h.send_header('Content-Length','11');h.send_header('Cache-Control','no-store');h.send_header('Set-Cookie',f'{COOKIE}={value}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age={age}');h.end_headers();h.wfile.write(b'{"ok":true}')

def body_length(h,cap):
    if h.headers.get('Transfer-Encoding'):raise ValueError('Transfer encoding not accepted')
    n=int(h.headers.get('Content-Length','0'))
    if not 0<n<=cap:raise ValueError('Invalid request size')
    return n

def json_body(h,cap=512*1024):
    if h.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('JSON required')
    n=body_length(h,cap);b=h.rfile.read(n)
    if len(b)!=n:raise ValueError('Incomplete request')
    p=json.loads(b)
    if not isinstance(p,dict):raise ValueError('Invalid request')
    return p

def login(h):
    if not origin_ok(h):return fail(h,'Same-origin login required')
    now=time.monotonic()
    with AUTH_LOCK:
        ATTEMPTS[:]=[t for t in ATTEMPTS if now-t<60]
        if len(ATTEMPTS)>=15:return fail(h,'Too many attempts; retry in a minute',S.TOO_MANY_REQUESTS)
        ATTEMPTS.append(now)
    p=json_body(h,2048);accounts=staff_accounts.load()
    if accounts is None:
        v=p.get('key')
        if not isinstance(v,str) or not secrets.compare_digest(v.encode(),key().encode()):return fail(h,'Invalid Builder credentials')
        identity=(digest(key()),)
    else:
        name=p.get('username');password=p.get('password')
        if not staff_accounts.verify(accounts,name,password):return fail(h,'Invalid Builder credentials')
        identity=(staff_accounts.revision(accounts[name]),name)
    token=secrets.token_urlsafe(32)
    with AUTH_LOCK:
        for sid in list(SESSIONS):
            if SESSIONS[sid][0]<now:SESSIONS.pop(sid,None)
        SESSIONS.pop(session_id(h),None)
        if len(SESSIONS)>=32:SESSIONS.pop(min(SESSIONS,key=lambda x:SESSIONS[x][0]))
        SESSIONS[digest(token)]=(now+28800,*identity)
    return cookie(h,token,28800)

LOGIN=b'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Elite Game Builder</title><style>body{font:18px system-ui;background:#101927;color:#fff;max-width:460px;margin:12vh auto;padding:24px}input,button{box-sizing:border-box;width:100%;font:inherit;padding:12px;margin:12px 0}button{cursor:pointer}p{line-height:1.5}</style></head><body><h1>Elite Game Builder</h1><p>Private staff access.</p><form id="login"><label>Builder access key<input type="password" id="key" required autocomplete="current-password"></label><button>Sign in</button></form><p id="message" role="status"></p><script>document.getElementById('login').onsubmit=async e=>{e.preventDefault();const k=document.getElementById('key'),m=document.getElementById('message');try{const r=await fetch('/api/admin/game-builder/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key:k.value})});k.value='';const j=await r.json();if(!r.ok)throw Error(j.error||'Login failed');location.replace('/game-builder')}catch(e){m.textContent=e.message}}</script></body></html>'''

STAFF_LOGIN=LOGIN.replace(b'<form id="login">',b'<form id="login" method="post" action="/api/admin/game-builder/login">').replace(b'<label>Builder access key<input type="password" id="key" required autocomplete="current-password"></label>',b'<label>Username<input id="username" name="username" required autocomplete="username" autocapitalize="none"></label><label>Password<input type="password" id="key" name="password" required autocomplete="current-password"></label>').replace(b'JSON.stringify({key:k.value})',b'JSON.stringify({username:document.getElementById("username").value.trim().toLowerCase(),password:k.value})')

def login_page():return LOGIN if staff_accounts.load() is None else STAFF_LOGIN

def workspace():
    raw=Path(os.environ['ELITE_BUILDER_PRIVATE_ROOT'])
    if not raw.is_absolute() or raw.is_symlink():raise OSError('Invalid private Builder directory')
    root=raw.resolve(strict=True)
    # Operator creates this on the existing persistent disk, never inside web/assets.
    if not root.is_dir() or root in (Path('/'),PROJECT,PROJECT.parent,bank.DB_PATH.resolve().parent) or any(root.is_relative_to(PROJECT/x) for x in ('web','assets','game_builder')):raise OSError('Invalid private Builder directory')
    db=root/'authoring.sqlite3'
    if db.is_symlink() or db.resolve()==bank.DB_PATH.resolve():raise OSError('Invalid authoring database')
    with STORAGE_LOCK:
        if not db.exists():
            if not bank.DB_PATH.is_file():raise OSError('Network seed database unavailable')
            fd,name=tempfile.mkstemp(prefix='.seed-',dir=root);os.close(fd);tmp=Path(name)
            try:
                with closing(sqlite3.connect(bank.DB_PATH.resolve().as_uri()+'?mode=ro',uri=True,timeout=10)) as src,closing(sqlite3.connect(tmp)) as dst:
                    src.backup(dst)
                    dst.execute('DROP TABLE IF EXISTS hosted_game_drafts');dst.commit()
                os.replace(tmp,db)
            finally:tmp.unlink(missing_ok=True)
    return root

def master_path(root):return root/'MASTER ELITE TEMPLATE 56C3.qx'
def memory_guard():
    # Fail closed when measured headroom is low. On non-cgroup test hosts,
    # the worker's own address-space limit still bounds each job.
    for maximum,current in [('/sys/fs/cgroup/memory.max','/sys/fs/cgroup/memory.current'),('/sys/fs/cgroup/memory/memory.limit_in_bytes','/sys/fs/cgroup/memory/memory.usage_in_bytes')]:
        try:
            lim=int(Path(maximum).read_text());used=int(Path(current).read_text())
        except (OSError,ValueError):continue
        reclaimable = 0
        if maximum == '/sys/fs/cgroup/memory.max':
            try:
                stats = dict(
                    (key, int(value))
                    for key, value in (
                        line.split()
                        for line in Path(
                            '/sys/fs/cgroup/memory.stat'
                        ).read_text().splitlines()
                    )
                )
                values = [
                    stats['inactive_file'],
                    stats['file'],
                    stats['file_dirty'],
                    stats['file_writeback']
                ]
                if min(values) >= 0:
                    reclaimable = max(
                        0,
                        min(values[0], values[1], used)
                        - values[2] - values[3]
                    )
            except (OSError, ValueError, KeyError):
                pass
        if lim-used+reclaimable<1280*1024**2:raise ValueError('Live server has insufficient memory headroom for this conversion. Try during standby.')
        break

def run_worker(mode,source,output,settings='',font=''):
    memory_guard()
    result=subprocess.run([sys.executable,'-m','game_builder.builder_qx_worker',mode,str(source),str(output),str(settings),str(font)],cwd=PROJECT,capture_output=True,text=True,timeout=480,env={**os.environ,'PYTHONUTF8':'1'})
    if result.returncode:
        print('Builder QX worker failed:',result.returncode,result.stderr[-800:]);raise ValueError('QX processing stopped. Verify the approved master and server capacity.')
    return result.stdout

def storage_status(h,root):
    # Authenticated read-only snapshot. Never remove files or modify import limits.
    def disk(path):
        d=shutil.disk_usage(path)
        return {'total':d.total,'used':d.used,'free':d.free}
    def directory_bytes(path):
        if path.is_symlink() or not path.is_dir():return None
        total=0
        try:
            for folder,dirs,files in os.walk(path,followlinks=False,onerror=lambda e: (_ for _ in ()).throw(e)):
                dirs[:]=[d for d in dirs if not (Path(folder)/d).is_symlink()]
                for name in files:
                    p=Path(folder)/name
                    if not p.is_symlink() and p.is_file():total+=p.stat().st_size
            return total
        except OSError:return None
    private=disk(root);temporary=disk(tempfile.gettempdir())
    p=master_path(root);master=p.stat().st_size if p.is_file() and not p.is_symlink() else None
    db=root/'authoring.sqlite3';db_size=db.stat().st_size
    drafts=[]
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=2)) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hosted_game_drafts'").fetchone():
            for draft_key,title in conn.execute('SELECT draft_key,title FROM hosted_game_drafts ORDER BY created_at DESC'):
                if not re.fullmatch(r'hosted-[0-9a-f]{64}',draft_key):continue
                media_root=root/'hosted-media'
                size=None if media_root.is_symlink() else directory_bytes(media_root/draft_key)
                drafts.append({'title':title,'bytes':size})
    # Estimate only: the importer also checks actual extracted media and memory.
    import_limit=max(0,min(MAX_QX,private['free']-RESERVE-db_size,(temporary['free']-RESERVE)//4))
    export_required=master*5+RESERVE if master is not None else None
    return h._send_json({'ok':True,'private':private,'temporary':temporary,'master_bytes':master,
                         'drafts':drafts,'reserve_bytes':RESERVE,'import_limit_bytes':import_limit,
                         'export_required_bytes':export_required})

def setup_status(h,root):
    from . import sheet_qx_font as f
    p=master_path(root)
    return h._send_json({'ok':True,'online':True,'master_available':p.is_file() and not p.is_symlink(),'font_available':f.find_font() is not None,'private_free_mb':shutil.disk_usage(root).free//1024**2})

def setup_page(h):
    return h._send_bytes(b'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Elite Builder setup</title><style>body{font:17px system-ui;background:#101927;color:white;max-width:700px;margin:40px auto;padding:20px}section{border:1px solid #60768d;padding:20px;margin:16px 0}button,input{font:inherit;margin:10px 0}a{color:#9ed1ff}p{line-height:1.45}</style></head><body><h1>Elite Builder resources</h1><p>One-time setup for the shared online Builder. Install the verified MASTER ELITE TEMPLATE 56C3.qx. The previous master remains private and unchanged. Existing resources cannot be overwritten here.</p><p id="status"></p><section><label>Revised master QX<br><input id="master" type="file" accept=".qx"></label><br><button id="uploadMaster">Install approved master</button></section><section><label>Days One font (TTF/OTF)<br><input id="font" type="file" accept=".ttf,.otf"></label><br><button id="uploadFont">Install exact font</button></section><p id="result" role="status"></p><a href="/game-builder">Return to Game Builder</a><script>const b='/api/admin/game-builder/resources/',$=id=>document.getElementById(id);async function status(){const r=await fetch(b+'status');const j=await r.json();if(!r.ok)throw Error(j.error);$('status').textContent=`Master: ${j.master_available?'ready':'missing'} | Days One: ${j.font_available?'ready':'missing'} | Private disk free: ${j.private_free_mb} MiB`;$('uploadMaster').disabled=j.master_available;$('uploadFont').disabled=j.font_available;}async function upload(kind){const f=$(kind).files[0];if(!f)return;$('uploadMaster').disabled=$('uploadFont').disabled=true;$('result').textContent='Uploading and verifying...';try{const r=await fetch(b+kind,{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Elite-Builder-Resource':'1'},body:f});const j=await r.json();if(!r.ok)throw Error(j.error);$('result').textContent='Resource verified and saved.'}catch(e){$('result').textContent=e.message}finally{await status()}}$('uploadMaster').onclick=()=>upload('master');$('uploadFont').onclick=()=>upload('font');status().catch(e=>$('status').textContent=e.message)</script></body></html>''','text/html; charset=utf-8')

def install_resource(h,root,kind):
    from . import sheet_qx_export as e
    if h.headers.get('Content-Type')!='application/octet-stream' or h.headers.get('X-Elite-Builder-Resource')!='1':return fail(h,'Invalid resource upload')
    target=master_path(root) if kind=='master' else root/'DaysOne-Regular.ttf'
    if target.exists() or target.is_symlink():return fail(h,'Resource already installed; no overwrite',S.CONFLICT)
    n=body_length(h,MAX_QX if kind=='master' else 4*1024**2)
    if shutil.disk_usage(root).free<n+RESERVE:raise ValueError('Insufficient persistent storage')
    if not HEAVY.acquire(False):return fail(h,'Another QX operation is running',S.CONFLICT)
    try:
        if target.exists():return fail(h,'Resource already installed',S.CONFLICT)
        with tempfile.TemporaryDirectory(prefix='elite-resource-') as work:
            p=Path(work)/'upload';v=Path(work)/'check.qx'
            with p.open('wb') as f:e.read_exact(h,n,f)
            if kind=='master':
                if shutil.disk_usage(work).free<n*4+RESERVE:raise ValueError('Insufficient temporary storage')
                run_worker('master',p,v)
            else:
                from PIL import ImageFont
                if ImageFont.truetype(str(p),16).getname()[0].casefold()!='days one':raise ValueError('Select the actual Days One font')
            fd,name=tempfile.mkstemp(prefix='.resource-',dir=root);os.close(fd);tmp=Path(name)
            try:shutil.copyfile(p,tmp);os.replace(tmp,target)
            finally:tmp.unlink(missing_ok=True)
        return h._send_json({'ok':True})
    finally:HEAVY.release()

# Weekly reference retrieval only. No proxy credentials or redirects to private addresses.
PICTURE_FETCH_LIMIT = threading.BoundedSemaphore(2)
def fetch_weekly_picture(url):
    import socket, ssl, ipaddress, http.client, io, warnings
    from urllib.parse import urlsplit, urljoin
    from PIL import Image, ImageOps
    if not isinstance(url,str) or len(url)>4096:raise ValueError('Invalid picture URL')
    deadline=time.monotonic()+20
    context=ssl.create_default_context()
    def public_ip(address):
        ip=ipaddress.ip_address(address)
        if ip.version==6 and ip.ipv4_mapped:ip=ip.ipv4_mapped
        return ip.is_global and not ip.is_multicast and not ip.is_reserved and not ip.is_loopback and not ip.is_link_local and not ip.is_unspecified
    for hop in range(4):
        if len(url)>4096 or any(ord(c)<33 or ord(c)>126 for c in url) or '\\' in url:raise ValueError('Invalid picture URL')
        u=urlsplit(url);host=u.hostname
        if u.scheme!='https' or not host or u.username is not None or u.password is not None or u.port not in (None,443) or not re.fullmatch(r'[a-zA-Z0-9.-]+',host) or host.lower().rstrip('.')=='play.elitetrivia.net':raise ValueError('Only public HTTPS image URLs are supported')
        addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
        if not addresses or any(not public_ip(item[4][0]) for item in addresses):raise ValueError('Non-public image address blocked')
        # Pin the verified address: do not resolve the hostname again during connection.
        family,kind,proto,_,addr=addresses[0]
        remaining=deadline-time.monotonic()
        if remaining<=0:raise ValueError('Image download timed out')
        conn=http.client.HTTPSConnection(host,443,timeout=min(6,remaining),context=context)
        raw=socket.socket(family,kind,proto)
        try:
            raw.settimeout(min(6,remaining));raw.connect(addr)
            conn.sock=context.wrap_socket(raw,server_hostname=host)
            conn.request('GET',(u.path or '/')+('?' + u.query if u.query else ''),headers={'User-Agent':'EliteTriviaBuilder/1.0','Accept':'image/jpeg,image/png,image/webp','Accept-Encoding':'identity','Connection':'close'})
            response=conn.getresponse()
            if response.status in (301,302,303,307,308):
                location=response.getheader('Location')
                if not location or hop==3:raise ValueError('Image redirect limit reached')
                url=urljoin(url,location);continue
            if response.status!=200:raise ValueError('Image provider refused the download')
            if response.getheader('Content-Encoding','identity').lower()!='identity':raise ValueError('Unsupported image encoding')
            length=response.getheader('Content-Length')
            if length and not 0<int(length)<=10*1024**2:raise ValueError('Image exceeds 10 MiB')
            data=bytearray()
            while True:
                if time.monotonic()>deadline:raise ValueError('Image download timed out')
                chunk=response.read1(65536)
                if not chunk:break
                data.extend(chunk)
                if len(data)>10*1024**2:raise ValueError('Image exceeds 10 MiB')
            with warnings.catch_warnings():
                warnings.simplefilter('error',Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(data)) as image:
                    if image.format not in ('JPEG','PNG','WEBP') or image.width*image.height>16_000_000:raise ValueError('Unsupported image or dimensions')
                    image.load();image=ImageOps.exif_transpose(image);image.thumbnail((1000,1000));out=io.BytesIO();image.convert('RGBA').save(out,format='PNG')
                    return out.getvalue()
        finally:
            conn.close();raw.close()
    raise ValueError('Image unavailable')

def weekly_picture(h):
    payload=json_body(h,8192)
    if set(payload)!={'url'}:raise ValueError('Invalid picture request')
    if not PICTURE_FETCH_LIMIT.acquire(False):return fail(h,'Picture retrieval busy; try again',S.TOO_MANY_REQUESTS)
    try:
        try:data=fetch_weekly_picture(payload['url'])
        except Exception:return fail(h,'Could not retrieve this picture. Try another suggestion or upload your own.',S.BAD_REQUEST)
        return h._send_bytes(data,'image/png')
    finally:PICTURE_FETCH_LIMIT.release()

def stage_weekly_mp3(h, entries, remaining, folder, read_exact):
    """Stream private weekly uploads to the temporary export directory."""
    from . import saved_qx_pictures as pic
    if not isinstance(entries,list) or len(entries)>len(pic.SLOTS)+len(wm.ROULETTE_STREAMS)+len(wm.WAGER_STREAMS)+len(wm.SPECIAL_MUSIC):raise ValueError('Invalid timer music list')
    seen=set();total=0
    for entry in entries:
        if not isinstance(entry,dict) or set(entry) not in ({'slot','size'},{'slot','size','start_ms'}):raise ValueError('Invalid timer music metadata')
        start_ms=entry.get('start_ms',0)
        if type(start_ms) is not int or not 0<=start_ms<=3_600_000:raise ValueError('Invalid timer music start')
        slot=entry['slot'];size=entry['size']
        if not isinstance(slot,str) or slot not in (set(pic.SLOTS)|set(wm.ROULETTE_STREAMS)|set(wm.WAGER_STREAMS)|set(wm.SPECIAL_MUSIC)) or slot in seen or type(size) is not int or not 4096<=size<=wm.MAX_FILE:raise ValueError('Invalid timer music slot or size')
        seen.add(slot);total+=size
    if total!=remaining or total>wm.MAX_MUSIC:raise ValueError('Timer music upload length mismatch or exceeds 192 MiB')
    selections=[]
    for entry in entries:
        slot=entry['slot'];target=Path(folder)/(slot+'.mp3')
        with target.open('xb') as out:read_exact(h,entry['size'],out)
        with target.open('rb') as stream:
            prefix=stream.read(3)
            if not (prefix==b'ID3' or prefix[:2] in (b'\xff\xfb',b'\xff\xf3',b'\xff\xf2')):raise ValueError(slot+': invalid MP3')
            stream.seek(0);digest=hashlib.file_digest(stream,'sha256').hexdigest()
        selections.append({'slot':slot,'path':str(target),'sha256':digest,'start_ms':entry.get('start_ms',0)})
    return selections

def export(h,root):
    from . import sheet_qx_export as e, sheet_qx_font as f
    if h.headers.get('Content-Type')!='application/octet-stream' or h.headers.get('X-Elite-Sheet-QX')!='1':return fail(h,'Invalid export request')
    n=body_length(h,wm.MAX_MUSIC+wm.MAX_MOVIE+wm.MAX_EXPORT_META)
    meta=int(h.headers.get('X-Elite-Row-Bytes','0'))
    if h.headers.get('X-Elite-Use-Master')!='1' or not 0<meta<=min(n,wm.MAX_EXPORT_META) or n-meta>wm.MAX_MUSIC+wm.MAX_MOVIE:return fail(h,'Use the approved server master',S.BAD_REQUEST)
    p=master_path(root)
    if p.is_symlink() or not p.is_file():return fail(h,'Install the shared master in Builder resources first',S.CONFLICT)
    if not HEAVY.acquire(False):return fail(h,'Another QX operation is running',S.CONFLICT)
    try:
        # Import shuffles once. Keep the staff-reviewed answer order at export.
        data=json.loads(e.read_exact(h,meta).decode('utf-8'));rows=e.clean_rows(data['rows']);font=f.find_font() if data.get('autofit') is True else None
        if data.get('autofit') is True and not font:raise ValueError('Exact Days One font not installed')
        if shutil.disk_usage(tempfile.gettempdir()).free<p.stat().st_size*5+4*(n-meta)+2*meta+RESERVE:raise ValueError('Insufficient temporary storage')
        with tempfile.TemporaryDirectory(prefix='elite-online-qx-') as d:
            from . import saved_qx_pictures as pic
            pictures=pic.stage_sheet(data.get('pictures',{}),Path(d))
            from . import saved_qx_media as media
            movie_entry=data.get('movie')
            if movie_entry is not None and (not isinstance(movie_entry,dict) or set(movie_entry)!={'size'} or type(movie_entry['size']) is not int or not 4096<=movie_entry['size']<=wm.MAX_MOVIE or movie_entry['size']>n-meta):raise ValueError('Invalid R3Q2 movie metadata')
            movie_size=movie_entry['size'] if movie_entry else 0
            selections=stage_weekly_mp3(h,data.get('music',[]),n-meta-movie_size,Path(d),e.read_exact)
            movie=media.stage_movie(h,movie_entry,Path(d),e.read_exact)
            placeholders={r['slot'] for r in rows if r['special']}
            if placeholders & (set(pictures)|{x['slot'] for x in selections}|({'R3Q2'} if movie else set())):raise ValueError('Enable editing for selected special media before export')
            src=Path(d)/'template.qx';dst=Path(d)/'export.qx';settings=Path(d)/'settings.json';shutil.copyfile(p,src);settings.write_text(json.dumps({'rows':rows,'pictures':pictures,'selections':selections,'movie':movie}),encoding='utf-8')
            del data
            summary=json.loads(run_worker('sheet-export-56c3',src,dst,settings,font or '').splitlines()[-1])
            summary['warnings']=summary['warnings'][:12]
            h.send_response(S.OK);h.send_header('Content-Type','application/octet-stream');h.send_header('Content-Length',str(dst.stat().st_size));h.send_header('Cache-Control','no-store');h.send_header('Content-Disposition','attachment; filename="Elite-Game-Converted.qx"');h.send_header('X-Elite-QX-Review',quote(json.dumps(summary,ensure_ascii=True)));h.end_headers()
            with dst.open('rb') as stream:shutil.copyfileobj(stream,h.wfile,1024*1024)
    finally:HEAVY.release()

def export_saved(h,root):
    from . import hosted_review as review, sheet_qx_export as e, sheet_qx_font as f, saved_qx_export as saved
    if not origin_ok(h):return fail(h,'Same-origin request required')
    data=json_body(h,4096)
    if set(data)!={'key','revision','confirm_manual'} or data['confirm_manual'] is not True or not isinstance(data['key'],str) or not isinstance(data['revision'],str):raise ValueError('Refresh the draft and confirm manual media finishing')
    if not re.fullmatch(r'[0-9a-f]{64}',data['revision']):raise ValueError('Invalid saved revision')
    master=master_path(root)
    if master.is_symlink() or not master.is_file():return fail(h,'Install the approved shared master first',S.CONFLICT)
    if not HEAVY.acquire(False):return fail(h,'Another QX operation is running',S.CONFLICT)
    try:
        draft=review.detail(data['key'])
        if draft['saved_state']['revision']!=data['revision']:return fail(h,'Saved draft changed. Refresh before exporting.',S.CONFLICT)
        rows,warnings=saved.rows_from_draft(draft,e.clean_rows)
        font=f.find_font()
        if not font:raise ValueError('Exact Days One font not installed')
        if shutil.disk_usage(tempfile.gettempdir()).free<master.stat().st_size*5+RESERVE:raise ValueError('Insufficient temporary storage')
        original=saved.sha(master)
        with tempfile.TemporaryDirectory(prefix='elite-saved-qx-') as d:
            src=Path(d)/'master.qx';dst=Path(d)/'export.qx';settings=Path(d)/'settings.json'
            from . import saved_qx_media as media
            selections=media.stage(draft,Path(d),review.asset)
            from . import saved_qx_pictures as pic
            pictures=pic.stage_saved(draft,Path(d),review.asset)
            shutil.copyfile(master,src);settings.write_text(json.dumps({'rows':rows,'selections':selections,'pictures':pictures}),encoding='utf-8')
            summary=json.loads(run_worker('saved-export',src,dst,settings,font).splitlines()[-1])
            if saved.sha(master)!=original:raise ValueError('Master changed during export')
            if review.detail(data['key'])['saved_state']['revision']!=data['revision']:return fail(h,'Saved draft changed during export. Refresh and retry.',S.CONFLICT)
            summary['revision']=data['revision'];summary['manual']+=warnings;summary['warnings']=summary['warnings'][:12]
            # Bound the HTTP header; complete manual warning remains visible in the browser.
            summary['manual']=[x[:300] for x in summary['manual']]
            h.send_response(S.OK);h.send_header('Content-Type','application/octet-stream');h.send_header('Content-Length',str(dst.stat().st_size));h.send_header('Cache-Control','no-store');h.send_header('Content-Disposition','attachment; filename="Elite-Saved-Draft-REVIEW.qx"');h.send_header('X-Elite-QX-Review',quote(json.dumps(summary,ensure_ascii=True)));h.end_headers()
            with dst.open('rb') as stream:shutil.copyfileobj(stream,h.wfile,1024*1024)
    finally:HEAVY.release()

def dispatch(h,path,query):
    if not configured() or not host_ok(h):return fail(h,'Online Builder disabled')
    try:
        if h.command=='POST':h.connection.settimeout(60)
        if h.command=='POST' and path==BASE+'/login':return login(h)
        if not authenticated(h):
            if h.command=='GET' and path in PAGES:return h._send_bytes(login_page(),'text/html; charset=utf-8')
            return fail(h,'Sign into the private Game Builder first',S.UNAUTHORIZED)
        if h.command=='POST' and path==BASE+'/logout':
            with AUTH_LOCK:SESSIONS.pop(session_id(h),None)
            return cookie(h,'',0)
        root=workspace()
        with scope.use(root):
            if path.startswith(BASE+'/weekly-drafts/'):
                from . import weekly_drafts
                return weekly_drafts.respond(h,root,path.rsplit('/',1)[1],query)
            if h.command=='GET':
                if path in PAGES:
                    html=(PROJECT/'web/game_builder.html').read_text(encoding='utf-8').replace('<head>','<head><script>window.ELITE_ONLINE_BUILDER=true;</script>',1)
                    return h._send_bytes(html.encode(),'text/html; charset=utf-8')
                if path==BASE+'/resources':return setup_page(h)
                if path==BASE+'/resources/status':return setup_status(h,root)
                if path==BASE+'/storage':return storage_status(h,root)
                if path==BASE+'/games':
                    from .admin_game_list import get_review_games
                    return h._send_json({'ok':True,'games':get_review_games()})
                if path==BASE:
                    from .admin_data import get_game_builder_payload
                    return h._send_json({'ok':True,'game':get_game_builder_payload(query.get('game_key',['regular-blitz-test-2022-001'])[0])})
                if path==BASE+'/hosted-drafts' or path.startswith(BASE+'/hosted-drafts/'):
                    from .hosted_review import serve
                    return serve(h,path,query)
                return fail(h,'Unknown Builder route',S.NOT_FOUND)
            if h.command!='POST':return fail(h,'Unsupported request',S.METHOD_NOT_ALLOWED)
            if path in (BASE+'/resources/master',BASE+'/resources/font'):return install_resource(h,root,path.rsplit('/',1)[1])
            if path==BASE+'/windows-export':
                from . import windows_export
                return windows_export.export(h,sys.modules[__name__])
            if path==BASE+'/hosted-publish':
                from . import hosted_publish
                p=json_body(h,4096)
                if not HEAVY.acquire(False):return fail(h,'Another Builder operation is running',S.CONFLICT)
                try:return h._send_json(hosted_publish.perform(p))
                finally:HEAVY.release()
            if path==BASE+'/hosted-drafts/session/delete-import':
                from . import hosted_delete, weekly_drafts
                weekly_drafts.owner_root(root,h)  # individual staff login required
                p=json_body(h,4096)
                if not HEAVY.acquire(False):return fail(h,'Another QX operation is running',S.CONFLICT)
                try:return h._send_json(hosted_delete.delete(p.get('key'),p.get('title'),p.get('revision')))
                finally:HEAVY.release()
            if path==BASE+'/hosted-drafts/session/sheet-host-notes':
                from . import sheet_host_notes as notes
                try:
                    result=notes.research(json_body(h,24*1024))
                except notes.ResearchUnavailable as exc:
                    return fail(h,str(exc),S.SERVICE_UNAVAILABLE)
                return h._send_json({'ok':True,**result})
            if path==BASE+'/hosted-drafts/session/sheet-picture':return weekly_picture(h)
            if path==BASE+'/hosted-drafts/session/sheet-export':return export(h,root)
            if path==BASE+'/hosted-drafts/session/saved-export':return export_saved(h,root)
            if path==BASE+'/hosted-drafts/session/import-qx':
                if not HEAVY.acquire(False):return fail(h,'Another QX operation is running',S.CONFLICT)
                try:
                    memory_guard()
                    if body_length(h,MAX_QX)>shutil.disk_usage(root).free-RESERVE:raise ValueError('Insufficient private storage')
                    from .hosted_sessions import respond
                    return respond(h,path,'POST')
                finally:HEAVY.release()
            if path.startswith(BASE+'/hosted-drafts/session/'):
                from .hosted_sessions import respond
                return respond(h,path,'POST')
            p=json_body(h)
            with WRITE:
                if path==BASE+'/game-publication':
                    if p.get('action','preflight')!='preflight':return fail(h,'Live Network publication remains disabled online')
                    from .admin_publish import preflight_game
                    result=preflight_game(str(p.get('game_key','')))
                elif path==BASE+'/save':
                    from .admin_save import save_game_builder_question
                    result=save_game_builder_question(p)
                elif path==BASE+'/review':
                    from .admin_review import review_game_builder_question
                    result=review_game_builder_question(p)
                elif path==BASE+'/auto-build':
                    from .admin_auto_build import build_auto_games
                    result=build_auto_games(int(p.get('days',7)),p.get('start_date') or None)
                elif path==BASE+'/ai-prep':
                    from .admin_ai import prepare_admin_game_slot
                    result=prepare_admin_game_slot(p)
                else:return fail(h,'Unknown Builder route',S.NOT_FOUND)
            return h._send_json({'ok':True,'result':result})
    except (BrokenPipeError,ConnectionResetError):h.close_connection=True
    except (ValueError,TypeError,KeyError,LookupError) as e:return fail(h,str(e)[:220],S.BAD_REQUEST)
    except (OSError,sqlite3.Error,subprocess.TimeoutExpired) as e:
        print('Private Builder operation unavailable:',type(e).__name__);return fail(h,'Private Builder storage or processing unavailable',S.SERVICE_UNAVAILABLE)
    except Exception as e:
        print('Private Builder error:',type(e).__name__);return fail(h,'Builder operation failed; see server console',S.INTERNAL_SERVER_ERROR)

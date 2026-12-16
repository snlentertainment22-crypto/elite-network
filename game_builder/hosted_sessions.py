"""Local hosted registration test. Never use Network teams or expose draft answers."""
import hashlib, json, re, secrets, sqlite3, time, io, os, tempfile, base64
from urllib.parse import urlsplit, parse_qs, urlencode
from contextlib import contextmanager
from pathlib import Path
from http import HTTPStatus
from . import hosted_review as review
from . import hosted_gameplay as game
BASE=review.BASE+'/session'
ALPHABET='23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
TOKEN=re.compile(r'[A-Za-z0-9_-]{43}\Z')

class Rejected(ValueError): pass

def digest(value): return hashlib.sha256(value.encode()).hexdigest()

@contextmanager
def db():
    folder=review.private_root()
    folder.mkdir(exist_ok=True)
    if folder.is_symlink(): raise OSError('Invalid private folder')
    path=folder/'hosted_sessions.sqlite3'
    if path.is_symlink(): raise OSError('Invalid session file')
    c=sqlite3.connect(path,timeout=10,isolation_level=None); c.row_factory=sqlite3.Row
    try:
        c.execute('PRAGMA foreign_keys=ON')
        c.executescript('''CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,draft_key TEXT NOT NULL,title TEXT NOT NULL,code TEXT UNIQUE NOT NULL,created INTEGER NOT NULL,expires INTEGER NOT NULL,status TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS teams(id TEXT PRIMARY KEY,event_id TEXT NOT NULL REFERENCES events(id),number INTEGER NOT NULL,name TEXT NOT NULL,normalized TEXT NOT NULL,token_hash TEXT NOT NULL,score INTEGER NOT NULL DEFAULT 0, UNIQUE(event_id,token_hash),UNIQUE(event_id,number),UNIQUE(event_id,normalized));''')
        c.execute("CREATE TABLE IF NOT EXISTS preview_checkpoints(event_id TEXT NOT NULL REFERENCES events(id), slot INTEGER NOT NULL, saved INTEGER NOT NULL, snapshot TEXT NOT NULL, PRIMARY KEY(event_id,slot))")
        game.init(c)
        c.execute('BEGIN IMMEDIATE')
        c.execute("UPDATE events SET status='ended' WHERE status!='ended' AND expires<=?",(int(time.time()),))
        yield c
        c.commit()
    except BaseException:
        c.rollback(); raise
    finally: c.close()

def active(c): return c.execute("SELECT * FROM events WHERE status!='ended' ORDER BY created DESC LIMIT 1").fetchone()
def public_team(row): return {k:row[k] for k in ('id','number','name','score')}
def speed_bonus_results(c,event,gameplay):
    """Read-only TV award summary, only after the current question is scored."""
    slot=gameplay.get('slot')
    if gameplay.get('phase')!='reveal' or type(slot) is not int or not 0<=slot<24:return []
    if not c.execute('SELECT 1 FROM hosted_score_finalized WHERE event_id=? AND slot=?',(event['id'],slot)).fetchone():return []
    rows=c.execute("""SELECT t.name,t.number,l.bonus FROM hosted_score_ledger l
      JOIN teams t ON t.id=l.team_id AND t.event_id=l.event_id
      JOIN hosted_input_records r ON r.event_id=l.event_id AND r.slot=l.slot AND r.team_id=l.team_id AND r.phase='timer'
      WHERE l.event_id=? AND l.slot=? AND l.correct=1 AND l.bonus>0
      ORDER BY r.response_ms,r.accepted_at,r.team_id LIMIT 3""",(event['id'],slot)).fetchall()
    return [{'place':i,'name':r['name'],'number':r['number'],'bonus':r['bonus']} for i,r in enumerate(rows,1)]
def roster(c,event):
    if not event:return None
    gameplay=game.info(c,event)
    return {**dict(event),'teams':sorted([{**public_team(t),'rank':i} for i,t in enumerate(game.ranked(c,event),1)],key=lambda t:t['number']), 'gameplay':gameplay,'speed_bonus_results':speed_bonus_results(c,event,gameplay)}
# Step 53B: transient local host command bridge. Never persist/replay commands.
# Accessed only inside db()'s BEGIN IMMEDIATE transaction; the existing localhost
# and same-origin request gate applies to every action. No player route access.
CONTROL_ACTIONS=('next','stop','pause')
_control={}
CONTROL_FRESH=5.0
COMMAND_TTL=3.0

def control_entry(event):
    eid=event['id']
    if _control.get('event_id')!=eid:
        _control.clear()
        _control.update(event_id=eid, snapshot=None, heartbeat=0, offer=None,
                        pending=None, inflight=None, receipt=None)
    return _control

def control_expire(b,now):
    for key in ('pending','inflight'):
        item=b[key]
        if item and now>item['expires']:
            b['receipt']={'id':item['id'],'status':'expired' if key=='pending' else 'unconfirmed'}
            b[key]=None
            b['offer']=None

def control_status(c,event):
    if not event:return None
    b=control_entry(event); now=time.monotonic();control_expire(b,now)
    s=game.current(c,event); snap=b['snapshot']
    online=bool(s and snap and now-b['heartbeat']<=CONTROL_FRESH and s['rev']==snap['rev'])
    return {'online':online,'offer':b['offer'] if online and not (b['pending'] or b['inflight']) else None,
            'buttons':snap['buttons'] if online else {},'phase':s['phase'] if s else 'waiting',
            'slot':s['slot'] if s else None,'paused':bool(s and s['paused']),
            'busy':bool(b['pending'] or b['inflight']), 'receipt':b['receipt']}

def control_poll(c,event,p):
    b=control_entry(event);now=time.monotonic();control_expire(b,now)
    s=game.current(c,event); snap=p.get('snapshot')
    if not isinstance(snap,dict) or set(snap)!= {'rev','stamp','buttons'}:raise Rejected('Invalid controller state.')
    rev=snap['rev'];stamp=snap['stamp'];buttons=snap['buttons']
    if type(rev) is not int or not isinstance(stamp,str) or not re.fullmatch(r'[A-Za-z0-9:_-]{1,100}',stamp) or not isinstance(buttons,dict) or set(buttons)!=set(CONTROL_ACTIONS) or any(type(v) is not bool for v in buttons.values()):raise Rejected('Invalid controller state.')
    receipt=p.get('receipt')
    if receipt is not None:
        if not isinstance(receipt,dict) or set(receipt)!= {'id','status'} or receipt['status'] not in ('dispatched','rejected'):raise Rejected('Invalid control receipt.')
        if b['inflight'] and receipt['id']==b['inflight']['id']:
            b['receipt']=receipt.copy(); b['inflight']=None;b['offer']=None
    if not s or rev!=s['rev']:
        return {'command':None}
    if b['snapshot']!=snap or now-b['heartbeat']>CONTROL_FRESH:
        b['offer']=None
        if b['pending']:
            b['receipt']={'id':b['pending']['id'],'status':'rejected'}; b['pending']=None
    b['snapshot']=snap;b['heartbeat']=now
    item=b['pending']
    if item:
        b['pending']=None;b['inflight']=item;b['offer']=None
        # Consume before dispatch. A lost HTTP response is never retried.
        return {'command':{**{k:item[k] for k in ('id','action','snapshot')},'ttl_ms':max(0,int((item['expires']-now)*1000))}}
    if not b['inflight'] and b['offer'] is None and any(buttons.values()):b['offer']=secrets.token_urlsafe(16)
    return {'command':None}

def control_send(c,event,p):
    status=control_status(c,event);b=control_entry(event);action=p.get('command'); offer=p.get('offer')
    if not isinstance(action,str) or action not in CONTROL_ACTIONS:raise Rejected('Unknown control command.')
    if not status['online'] or status['busy'] or not status['offer'] or not isinstance(offer,str) or not secrets.compare_digest(offer,status['offer']) or not status['buttons'].get(action):raise Rejected('Control unavailable or changed. Wait for the next refresh.')
    item={'id':secrets.token_urlsafe(16),'action':action,'snapshot':b['snapshot'],'expires':time.monotonic()+COMMAND_TTL}
    b['offer']=None;b['pending']=item;b['receipt']={'id':item['id'],'status':'queued'}
    return control_status(c,event)

# STEP55C: current-question notes on the existing local host-only analyzer route.
# Cache only one successful question lookup, not an entire manifest or player data.
_host_notes_cache = {}
_HOST_NOTE_PHASES = frozenset(('category','question','choices','timer','reveal','scores',
                               'wager','movie_intro','movie','movie_ready',
                               'final_wager','final_submit','final_reveal'))

def current_host_notes(c,event,control):
    if not event or not control or not control.get('online'):
        _host_notes_cache.clear()
        return None
    s=game.current(c,event)
    if not s or s['phase'] not in _HOST_NOTE_PHASES or not 0<=s['slot']<24:
        _host_notes_cache.clear()
        return None
    slot=s['slot']
    cache_key=(event['id'],event['draft_key'],slot)
    if _host_notes_cache.get('key')!=cache_key:
        _host_notes_cache.clear()
        try:
            q=review.detail(event['draft_key'])['manifest']['slots'][slot]
            if q.get('slot')!=f'R{slot//6+1}Q{slot%6+1}':
                raise ValueError('Unexpected question position')
            notes=q.get('host_notes') or ''
            if not isinstance(notes,str):raise ValueError('Invalid host notes')
        except (OSError,ValueError,LookupError,sqlite3.Error,TypeError,AttributeError):
            return {'slot':slot,'status':'unavailable','text':''}
        _host_notes_cache.update(key=cache_key,text=notes.strip())
    return {'slot':slot,'status':'ready','text':_host_notes_cache['text']}

# STEP55D: separate private presentation overrides; never edit imported manifest.
_LAYOUT_ROLES = ('question','reference','final')

def layout_rectangle(value):
    if not isinstance(value,dict) or set(value)!= {'x','y','w','h'}:
        raise Rejected('Invalid picture rectangle.')
    if any(type(v) is not int for v in value.values()):raise Rejected('Picture coordinates must be whole pixels.')
    x,y,w,h=(value[k] for k in ('x','y','w','h'))
    if x<0 or y<0 or w<20 or h<20 or x+w>1600 or y+h>900:
        raise Rejected('Picture must fit inside the 1600 × 900 stage.')
    return value.copy()

def layout_file(key):
    row=review.records(key)
    root=review.private_root()
    folder=root/key
    if folder.is_symlink() or not folder.is_dir() or Path(row['asset_directory']).resolve()!=folder:
        raise Rejected('Private draft folder unavailable.')
    path=folder/'picture_layout_v1.json'
    if path.is_symlink():raise Rejected('Invalid picture layout file.')
    return path, json.loads(row['manifest_json'])

def read_layout(path):
    if not path.exists():return {}
    if not path.is_file() or path.stat().st_size>65536:raise Rejected('Invalid saved picture layout.')
    data=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data,dict) or len(data)>72:raise Rejected('Invalid saved picture layout.')
    for k,v in data.items():
        if not re.fullmatch(r'(?:[0-9]|1[0-9]|2[0-3]):(?:question|reference|final)',k):raise Rejected('Invalid saved picture position.')
        layout_rectangle(v)
    return data

def layout_asset(manifest,slot,role):
    q=manifest['slots'][slot]; slides=q['slides']
    if role=='final':
        if not slides.get('typed_submission'):return None
        s=next((s for s in manifest['slides'] if s['slide']==slides.get('reveal')),None)
        i=next((i for i in (s or {}).get('items',[]) if i['class']=='IQLib.Shape' and i.get('assets',{}).get('m_shapeImageProxy')),None)
        ref=i['assets']['m_shapeImageProxy'] if i else None
    else:
        if slides.get('typed_submission'):return None
        s=next((s for s in manifest['slides'] if s['slide']==slides.get('question')),None)
        items=(s or {}).get('items',[])
        if role=='question':
            i=next((i for i in items if i['class']=='IQLib.Picture' and i.get('assets',{}).get('m_imageProxy',{}).get('stream')),None)
            ref=i['assets']['m_imageProxy'] if i else None
        else:
            i=next((i for i in items if i.get('condition_raw')==1 and i['class'] in ('IQLib.Shape','IQLib.Picture') and i.get('assets')),None)
            ref=next(iter(i['assets'].values())) if i else None
    ident=(ref or {}).get('stream')
    return ident if manifest.get('assets',{}).get(ident,{}).get('type') in ('jpg','png') else None

def picture_layout(c,event,action,p):
    key=p.get('key')
    if not isinstance(key,str) or not review.KEY.fullmatch(key):raise Rejected('Invalid draft key.')
    path,manifest=layout_file(key)
    data=read_layout(path)
    if action=='layout_get':return {'layout':data}
    if event and event['draft_key']==key:raise Rejected('This draft has an active multiplayer test. End it here in the editor before saving picture layouts.')
    slot=p.get('slot'); role=p.get('role')
    if type(slot) is not int or not 0<=slot<24 or role not in _LAYOUT_ROLES:
        raise Rejected('Invalid question or picture role.')
    if not layout_asset(manifest,slot,role):raise Rejected('This question has no matching picture.')
    k=f'{slot}:{role}'
    if 'expected' not in p or p['expected']!=data.get(k):raise Rejected('Picture layout changed in another tab. Reopen the editor.')
    if 'rectangle' not in p:raise Rejected('Missing rectangle.')
    if p['rectangle'] is None:data.pop(k,None)
    else:data[k]=layout_rectangle(p['rectangle'])
    # All writes are serialized by the existing local session transaction.
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,prefix='.picture-layout-',delete=False) as f:
            tmp=Path(f.name);json.dump(data,f,sort_keys=True);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if tmp is not None and tmp.exists():tmp.unlink()
    row=review.records(key)
    return {'layout':data,'saved_state':review.saved_state(row,review.read_edits(row),data)}

# STEP55D2: edits share the existing localhost-only transaction gate.
def question_edit(event,action,p):
    key=p.get('key')
    if event and event['draft_key']==key:raise Rejected('This draft has an active multiplayer test. End it here in the editor before saving.')
    if not isinstance(key,str) or not review.KEY.fullmatch(key):raise Rejected('Invalid draft key.')
    row=review.records(key);manifest=json.loads(row['manifest_json'])
    if action=='edit_upload':
        ident=p.get('upload');kind=p.get('kind');offset=p.get('offset');last=p.get('last')
        if not isinstance(ident,str) or not re.fullmatch(r'[0-9a-f]{32}',ident) or kind not in ('mp3','mp4') or type(offset) is not int or not 0<=offset<=256*1024*1024 or type(last) is not bool:raise Rejected('Invalid media upload.')
        chunk=base64.b64decode(p.get('chunk',''),validate=True)
        if not 0<len(chunk)<=512*1024 or offset+len(chunk)>256*1024*1024:raise Rejected('Media exceeds upload limit.')
        folder=review.edited_media_folder(row,True);temp=folder/('.upload-'+ident+'-'+kind)
        if review.current() is not None:
            import shutil
            if shutil.disk_usage(folder).free<len(chunk)+128*1024**2:raise Rejected('Private storage reserve reached.')
        if temp.is_symlink():raise Rejected('Invalid upload path.')
        if offset==0:
            # Remove stale incomplete uploads; finished media remains reusable.
            for stale in folder.glob('.upload-*'):
                if stale.is_file() and not stale.is_symlink() and time.time()-stale.stat().st_mtime>86400:stale.unlink()
            with temp.open('xb') as f:f.write(chunk)
        else:
            if not temp.is_file() or temp.stat().st_size!=offset:raise Rejected('Upload interrupted. Select the file again.')
            with temp.open('ab') as f:f.write(chunk)
        if not last:return {'offset':offset+len(chunk)}
        try:
            with temp.open('rb') as f:
                head=f.read(16);f.seek(0);sha=hashlib.file_digest(f,'sha256').hexdigest()
            if kind=='mp3' and not (head.startswith(b'ID3') or len(head)>1 and head[0]==255 and head[1]&224==224):raise Rejected('File does not look like an MP3.')
            if kind=='mp4' and head[4:8]!=b'ftyp':raise Rejected('File does not look like an MP4.')
            target=folder/(sha+'.'+kind)
            if target.is_symlink():raise Rejected('Invalid media destination.')
            if target.exists():
                with target.open('rb') as f:
                    if hashlib.file_digest(f,'sha256').hexdigest()!=sha:raise Rejected('Media integrity conflict.')
                temp.unlink()
            else:os.replace(temp,target)
            return {'id':sha,'offset':offset+len(chunk)}
        finally:
            if temp.exists():temp.unlink()
    index=p.get('slot')
    if type(index) is not int or not 0<=index<24:raise Rejected('Invalid question position.')
    data=review.read_edits(row);k=str(index)
    if 'expected' not in p or p['expected']!=data.get(k):raise Rejected('Question changed in another window. Reopen the editor.')
    value=p.get('edit')
    if value is None:raise Rejected('Question edit missing.')
    review.validate_edit(row,manifest,index,value);data[k]=value
    # Verify the effective game can be built before persisting.
    review.apply_edits(row,manifest,data)
    path=review.edit_path(row);tmp=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,prefix='.question-edits-',delete=False) as f:
            tmp=Path(f.name);json.dump(data,f,ensure_ascii=False,sort_keys=True);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if tmp is not None and tmp.exists():tmp.unlink()
    return {'draft':review.detail(key)}

def host(action,p):
    if action in ('start','attach'):
        key=p.get('key',''); draft=review.detail(key)
        if len(draft['manifest']['slots'])!=24: raise Rejected('A complete 24-question draft is required.')
    with db() as c:
        event=active(c)
        if action in ('start','attach'):review.records(key)  # re-check after acquiring event transaction
        if action in ('edit_save','edit_upload'):
            return question_edit(event,action,p)
        if action in ('start','attach') and 'expected_edit_revision' in p and p['expected_edit_revision']!=review.edit_revision(review.read_edits(review.records(key))):
            raise Rejected('Game was edited. Reopen the preview.')
        if action in ('layout_get','layout_save'):
            return picture_layout(c,event,action,p)
        if action=='attach' and event:
            if event['draft_key']!=key:raise Rejected('Another draft has an active local event. End it in the test console first.')
            if game.current(c,event):raise Rejected('A gameplay test is already in progress. End it using the registration console before starting a new preview.')
            c.execute("UPDATE events SET status='open' WHERE id=?",(event['id'],))
        elif action in ('start','attach'):
            if event: raise Rejected('End the existing registration test before starting another.')
            code=''.join(secrets.choice(ALPHABET) for _ in range(8)); now=int(time.time())
            c.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?)',(secrets.token_urlsafe(16),key,draft['title'],code,now,now+8*3600,'open'))
        elif action in ('control_poll','control_send'):
            if not event or p.get('event_id')!=event['id']:raise Rejected('That event is no longer active.')
            result=control_poll(c,event,p) if action=='control_poll' else control_send(c,event,p)
            return {'control':result}
        elif action=='phase':
            if not event or p.get('event_id')!=event['id']:raise Rejected('That event is no longer active.')
            game.transition(c,event,p,review.detail(event['draft_key']),Rejected)
        elif action=='checkpoint':
            if not event or p.get('event_id')!=event['id']:raise Rejected('That event is no longer active.')
            index=p.get('slot')
            if type(index) is not int or not 0<=index<24:raise Rejected('Invalid question position.')
            if not c.execute('SELECT 1 FROM hosted_score_finalized WHERE event_id=? AND slot=?',(event['id'],index)).fetchone():raise Rejected('Question not scored; checkpoint refused.')
            snapshot={'event_id':event['id'],'draft_key':event['draft_key'],'slot':index,'phase':'scores','preview_only':True,'teams':roster(c,event)['teams']}
            c.execute('INSERT OR IGNORE INTO preview_checkpoints VALUES(?,?,?,?)',(event['id'],index,int(time.time()),json.dumps(snapshot,ensure_ascii=False)))
        elif action in ('lock','unlock','end'):
            if not event or p.get('event_id')!=event['id']:raise Rejected('That event is no longer active.')
            c.execute('UPDATE events SET status=? WHERE id=?',({'lock':'locked','unlock':'open','end':'ended'}[action],event['id']))
        elif action not in ('status','analyzer'):raise Rejected('Unknown action.')
        event=active(c)
        result={'event':roster(c,event)}
        if action=='analyzer':
            result['analyzer']=game.analyzer(c,event) if event else None
            result['control']=control_status(c,event)
            result['host_notes']=current_host_notes(c,event,result['control'])
            result['completed_slots']=game.analyzer_completed_slots(c,event) if event else []
            slot=p.get('history_slot')
            if event and p.get('event_id')==event['id'] and type(slot) is int and slot in result['completed_slots']:
                # Historical metadata is loaded only on demand; never expose a future position.
                # A draft read failure must not take the live remote offline.
                try: draft=review.detail(event['draft_key'])
                except (OSError,ValueError,LookupError,sqlite3.Error,KeyError): draft=None
                result['history']=game.analyzer_history(c,event,slot,draft)
        return result

def player(action,p):
    token=p.get('token','')
    if not isinstance(token,str) or not TOKEN.fullmatch(token):raise Rejected('Invalid device credential.')
    th=digest(token)
    with db() as c:
        event=active(c)
        if not event:raise Rejected('No active registration test.')
        team=c.execute('SELECT * FROM teams WHERE event_id=? AND token_hash=?',(event['id'],th)).fetchone()
        if action=='join':
            code=p.get('code',''); name=p.get('name','')
            if not isinstance(code,str) or not secrets.compare_digest(code.strip().upper(),event['code']):raise Rejected('Invalid event code.')
            if not isinstance(name,str):raise Rejected('Enter a team name.')
            name=' '.join(name.strip().split())
            if not name or len(name)>40 or any(ord(x)<32 for x in name):raise Rejected('Enter a team name of 1–40 characters.')
            if team:
                if team['normalized']!=name.casefold():raise Rejected('This browser has already joined as another team.')
            else:
                if event['status']!='open':raise Rejected('Registration is closed.')
                if c.execute('SELECT 1 FROM teams WHERE event_id=? AND normalized=?',(event['id'],name.casefold())).fetchone():raise Rejected('That team name is already in use.')
                number=c.execute('SELECT COALESCE(MAX(number),0)+1 FROM teams WHERE event_id=?',(event['id'],)).fetchone()[0]
                if number>100:raise Rejected('Registration limit reached.')
                ident='team-'+secrets.token_urlsafe(12)
                c.execute('INSERT INTO teams(id,event_id,number,name,normalized,token_hash) VALUES(?,?,?,?,?,?)',(ident,event['id'],number,name,name.casefold(),th))
                team=c.execute('SELECT * FROM teams WHERE id=?',(ident,)).fetchone()
        elif action not in ('resume','submit'):raise Rejected('Unknown action.')
        if not team:raise Rejected('No registered team for this browser.')
        if action=='submit':
            if p.get('event_id')!=event['id']:raise Rejected('That event is no longer active.')
            game.submit(c,event,team,p,Rejected)
        gameplay=game.info(c,event,team,review.detail(event['draft_key']))
        return {'team':public_team(team),'event':{'id':event['id'],'status':event['status']},'gameplay':gameplay}

def respond(h,path,method):
    def fail(msg,status):
        h.close_connection=True
        return h._send_json({'ok':False,'error':msg},status)
    if not review.allowed(h):return fail('Hosted registration is localhost only.',HTTPStatus.FORBIDDEN)
    try:
        tail=path.removeprefix(BASE)
        if method=='POST' and tail in ('/sheet-import','/sheet-export'):
            from .sheet_qx_export import respond as sheet_qx
            return sheet_qx(h,tail[1:])
        if method=='POST' and tail=='/import-qx':
            from .hosted_qx_import import respond as import_qx
            return import_qx(h)
        if method=='GET' and tail=='/qr':
            import qrcode
            code=parse_qs(urlsplit(h.path).query).get('code',[''])[0]
            with db() as c:
                e=active(c)
                if not e or code!=e['code'] or e['status']!='open':return fail('Event not available.',HTTPStatus.NOT_FOUND)
            target=('https://' if review.current() is not None else 'http://')+h.headers['Host']+BASE+'/player?'+urlencode({'code':code})
            buf=io.BytesIO();qrcode.make(target).save(buf,format='PNG')
            return h._send_bytes(buf.getvalue(),'image/png')
        if method=='GET' and tail in ('/host','/player'):
            return h._send_bytes(Path(__file__).with_name('hosted_registration.html').read_bytes(),'text/html; charset=utf-8')
        if method!='POST' or tail not in ('/host','/player'):return fail('Not found.',HTTPStatus.NOT_FOUND)
        if (not review.same_origin(h) or h.headers.get('X-Elite-Hosted-Test')!='1' or h.headers.get('Content-Type','').split(';')[0]!='application/json' or h.headers.get('Transfer-Encoding')):return fail('Same-origin JSON request required.',HTTPStatus.FORBIDDEN)
        editing=tail=='/host' and h.headers.get('X-Elite-Question-Edit')=='1'
        length=int(h.headers.get('Content-Length','0'))
        if not 0<length<=(800000 if editing else 4096):return fail('Invalid request size.',HTTPStatus.BAD_REQUEST)
        p=json.loads(h.rfile.read(length)) if editing else h._read_json_body()
        if editing and (not isinstance(p,dict) or p.get('action') not in ('edit_save','edit_upload')):raise Rejected('Invalid editor action.')
        if not editing and isinstance(p,dict) and p.get('action') in ('edit_save','edit_upload'):raise Rejected('Editor request required.')
        if not isinstance(p,dict):raise Rejected('Invalid request.')
        result=(host if tail=='/host' else player)(p.get('action'),p)
        return h._send_json({'ok':True,**result})
    except Rejected as exc:return fail(str(exc),HTTPStatus.BAD_REQUEST)
    except (ValueError,LookupError,TypeError):return fail('Invalid request or event not available.',HTTPStatus.BAD_REQUEST)
    except (OSError,sqlite3.Error,KeyError):return fail('Hosted registration unavailable.',HTTPStatus.SERVICE_UNAVAILABLE)

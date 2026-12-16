"""Read-only localhost review of private hosted drafts. No publishing."""
import os, json, re, sqlite3, ipaddress, hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from http import HTTPStatus
from .question_bank import active_db_path
from .builder_scope import current
from .hosted_drafts import PROJECT

BASE='/api/admin/game-builder/hosted-drafts'
KEY=re.compile(r'hosted-[0-9a-f]{64}\Z')
ASSET=re.compile(r'[0-9a-fA-F]+\Z')
MIME={'jpg':'image/jpeg','png':'image/png','mp3':'audio/mpeg','mp4':'video/mp4'}

def allowed(h):
    if current() is not None:
        from .remote_builder import authenticated
        return authenticated(h)
    if os.environ.get('ELITE_HEADLESS')=='1' or h._elite_device_mode() or os.environ.get('RENDER') or os.environ.get('RENDER_SERVICE_ID'):
        return False
    try:
        if not ipaddress.ip_address(h.client_address[0]).is_loopback:return False
        host=urlsplit('http://'+h.headers.get('Host',''))
        if host.hostname not in ('localhost','127.0.0.1','::1') or host.username or host.password or host.path or host.query or host.fragment:return False
        if h.headers.get('Sec-Fetch-Site','') not in ('','none','same-origin'):return False
        if any(h.headers.get(n) for n in ('Forwarded','X-Forwarded-For','X-Forwarded-Host')):return False
        return True
    except ValueError:return False

def private_root():
    private=current()
    return (private/'hosted-media' if private is not None else PROJECT.parent/(PROJECT.name+' - Private Hosted Media')).resolve()

def same_origin(h):
    if current() is not None:
        from .remote_builder import origin_ok
        return origin_ok(h)
    return h.headers.get('Origin')=='http://'+h.headers.get('Host','')

def connect_ro():
    db=Path(active_db_path()).resolve(strict=True)
    if current() is None and not db.is_relative_to(PROJECT.resolve()):raise ValueError('Local project database required')
    c=sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=5)
    c.row_factory=sqlite3.Row
    return c

def records(key=None):
    c=connect_ro()
    try:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hosted_game_drafts'").fetchone():
            if key is None:return []
            raise LookupError('Hosted draft not found')
        if key is None:
            return [dict(r) for r in c.execute('SELECT draft_key,title,status,created_at FROM hosted_game_drafts ORDER BY created_at DESC')]
        if not KEY.fullmatch(key):raise LookupError('Hosted draft not found')
        row=c.execute('SELECT * FROM hosted_game_drafts WHERE draft_key=?',(key,)).fetchone()
        if row is None:raise LookupError('Hosted draft not found')
        return dict(row)
    finally:c.close()

# STEP55D2: separate editable overlay, original import remains immutable.
def edit_folder(row):
    root=private_root()
    folder=root/row['draft_key']
    if folder.is_symlink() or not folder.is_dir() or Path(row['asset_directory']).resolve()!=folder:
        raise ValueError('Invalid private draft directory')
    return folder

def edit_path(row):
    p=edit_folder(row)/'question_edits_v1.json'
    if p.is_symlink():raise ValueError('Invalid question edits file')
    return p

def read_edits(row):
    p=edit_path(row)
    if not p.exists():return {}
    if not p.is_file() or p.stat().st_size>2*1024*1024:raise ValueError('Invalid question edits file')
    data=json.loads(p.read_text(encoding='utf-8'))
    if not isinstance(data,dict) or any(k not in {str(i) for i in range(24)} for k in data):raise ValueError('Invalid question edits')
    return data

def edited_media_folder(row,create=False):
    p=edit_folder(row)/'edited_media'
    if p.is_symlink():raise ValueError('Invalid edited media folder')
    if create:p.mkdir(exist_ok=True)
    return p

def media_entry(row,manifest,ident,kind):
    if not isinstance(ident,str) or not ASSET.fullmatch(ident):raise ValueError('Invalid media identifier')
    existing=manifest['assets'].get(ident)
    if existing:
        if existing['type']!=kind:raise ValueError('Wrong media type')
        return existing
    if not re.fullmatch(r'[0-9a-f]{64}',ident):raise ValueError('Unknown media')
    p=edited_media_folder(row)/(ident+'.'+kind)
    if p.is_symlink() or not p.is_file() or not 0<p.stat().st_size<=256*1024*1024:raise ValueError('Replacement media unavailable')
    return {'type':kind,'file':'edited_media/'+p.name,'size':p.stat().st_size,'sha256':ident}

def media_targets(manifest,q):
    result={}
    for role in ('question','roulette_hint','wager_question','typed_submission','movie_instruction'):
        slide=next((s for s in manifest['slides'] if s['slide']==q['slides'].get(role)),None)
        if slide is None:continue
        for kind,cls,proxy in [('mp3','IQLib.SoundItem','m_binaryProxy'),('mp4','IQLib.VideoItem','m_videoProxy')]:
            if kind=='mp4' and role!='movie_instruction':continue
            if kind=='mp3' and role=='movie_instruction':continue
            item=next((i for i in slide['items'] if i['class']==cls and i.get('assets',{}).get(proxy,{}).get('stream')),None)
            if item is not None:result[role+':'+kind]=(slide,item,proxy,kind)
    return result

def validate_edit(row,manifest,index,e):
    q=manifest['slots'][index]
    if not isinstance(e,dict) or set(e)!= {'question','notes','choices','correct','accepted','question_font','answer_fonts','media'}:raise ValueError('Invalid question edit fields')
    def string(v,limit,required=False):
        if not isinstance(v,str) or len(v)>limit or (required and not v.strip()) or '\x00' in v:raise ValueError('Invalid question text or notes')
        return v
    string(e['question'],2000,True);string(e['notes'],12000)
    def font(v):
        if v is not None and (type(v) is not int or not 12<=v<=110):raise ValueError('Font size must be 12–110 or automatic')
    font(e['question_font'])
    if not isinstance(e['answer_fonts'],list):raise ValueError('Invalid answer font sizes')
    if not isinstance(e['choices'],list) or not isinstance(e['accepted'],list):raise ValueError('Invalid answers')
    if q['slides'].get('typed_submission'):
        if e['choices'] or e['answer_fonts'] or e['correct'] is not None or not 1<=len(e['accepted'])<=30:raise ValueError('Invalid typed final answers')
        for a in e['accepted']:string(a,160,True)
    else:
        if len(e['choices'])!=len(q['choices']) or len(e['answer_fonts'])!=len(q['choices']) or e['accepted']:raise ValueError('Choice count cannot change')
        for a in e['choices']:string(a,1000,True)
        for v in e['answer_fonts']:font(v)
        if e['correct'] not in [chr(64+c['number']) for c in q['choices']]:raise ValueError('Choose a correct answer')
    targets=media_targets(manifest,q)
    if not isinstance(e['media'],dict) or not set(e['media'])<=set(targets):raise ValueError('Invalid media role')
    for k,v in e['media'].items():
        if not isinstance(v,dict) or set(v)!= {'id','start','end'}:raise ValueError('Invalid media edit')
        kind=targets[k][3];media_entry(row,manifest,v['id'],kind)
        if any(type(v[n]) not in (int,float) or not 0<=v[n]<=86400 for n in ('start','end')) or not 0<v['end']-v['start']<=3600:raise ValueError('Invalid media start/end range')
    return e

def apply_edits(row,data,edits):
    for k,e in edits.items():
        index=int(k);q=data['slots'][index];validate_edit(row,data,index,e)
        old=q['question'];q['question']=e['question'];q['host_notes']=e['notes'];q['editor_question_font']=e['question_font'];q['editor_answer_fonts']=e['answer_fonts']
        old_choices={c['number']:c['text'] for c in q.get('choices',[])}
        if q['slides'].get('typed_submission'):q['accepted_answers']=e['accepted'][:]
        else:
            for c,text in zip(q['choices'],e['choices']):c['text']=text
            q['correct_letter']=e['correct'];q['correct_answer']=next(c['text'] for c in q['choices'] if chr(64+c['number'])==e['correct'])
        # Keep the private slide review aligned with the slot; never change geometry or timing.
        for role in ('question','wager_question','typed_submission','reveal'):
            s=next((s for s in data['slides'] if s['slide']==q['slides'].get(role)),None)
            if s is None:continue
            if isinstance(s.get('question'),dict) and s['question'].get('text')==old:s['question']['text']=q['question']
            if role=='question':s['host_notes']=e['notes']
            for item in s.get('items',[]):
                p=item.get('properties_raw',{})
                if item['class']=='IQLib.QuestionText' and p.get('TextItem+m_text')==old:p['TextItem+m_text']=q['question']
                if item['class']=='IQLib.Answer' and role=='question':
                    n=p.get('m_nAnswer');c=next((c for c in q.get('choices',[]) if c['number']==n),None)
                    if c and p.get('TextItem+m_text')==old_choices.get(n):p['TextItem+m_text']=c['text']
            if role=='question':
                for a in s.get('answers',[]):
                    n=a.get('number');c=next((c for c in q.get('choices',[]) if c['number']==n),None)
                    if c and a.get('text')==old_choices.get(n):a['text']=c['text']
        for role,v in e['media'].items():
            s,item,proxy,kind=media_targets(data,q)[role]
            entry=media_entry(row,data,v['id'],kind);data['assets'][v['id']]=entry
            item['assets'][proxy]={'stream':v['id'],'file':entry['file']}
            item['properties_raw']['_start']=round(v['start']*10000000);item['properties_raw']['_end']=round(v['end']*10000000)
    return data

def edit_revision(edits):
    return hashlib.sha256(json.dumps(edits,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode('utf-8')).hexdigest()

def saved_state(row,edits,layouts):
    """Fingerprint both saved overlays; never include transient browser edits."""
    revision=edit_revision({'draft_key':row['draft_key'],'question_edits':edits,'picture_layout':layouts})
    folder=edit_folder(row)
    stamps=[]
    for name in ('question_edits_v1.json','picture_layout_v1.json'):
        path=folder/name
        if path.is_symlink():raise ValueError('Invalid saved overlay')
        if path.is_file():stamps.append(path.stat().st_mtime)
    return {'revision':revision,'saved_at':datetime.fromtimestamp(max(stamps),timezone.utc).isoformat() if stamps else row['created_at'], 'edited':bool(stamps)}

def detail(key):
    row=records(key); data=json.loads(row['manifest_json'])
    edits=read_edits(row)
    from .hosted_sessions import read_layout
    layout_path=edit_folder(row)/'picture_layout_v1.json'
    if layout_path.is_symlink():raise ValueError('Invalid saved picture layout')
    layouts=read_layout(layout_path)
    return {'draft_key':key,'title':row['title'],'status':row['status'], 'manifest':apply_edits(row,data,edits), 'question_edits':edits, 'edit_revision':edit_revision(edits), 'picture_layout':layouts, 'saved_state':saved_state(row,edits,layouts)}

def asset(key, name):
    if not ASSET.fullmatch(name):raise LookupError('Media not found')
    row=records(key); entry=detail(key)['manifest']['assets'].get(name)
    if not entry or entry.get('type') not in MIME:raise LookupError('Media not found')
    ext=entry['type']; rel=f'media/{name}.{ext}' if entry['file'].startswith('media/') else f'edited_media/{name}.{ext}'
    if entry.get('file')!=rel:raise LookupError('Media not found')
    root=private_root()
    target=root/key; folder=Path(row['asset_directory'])
    if folder.resolve()!=target or folder.is_symlink() or (folder/'media').is_symlink() or (folder/'edited_media').is_symlink():raise LookupError('Media not found')
    p=folder/rel
    if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(target) or p.stat().st_size!=entry['size']:raise LookupError('Media not found')
    return p,MIME[ext]

def serve(h,path,query):
    if path.startswith(BASE+'/session/'):
        from .hosted_sessions import respond
        return respond(h,path,'GET')
    if not allowed(h):return h._send_json({'ok':False,'error':'Hosted review is localhost only'},HTTPStatus.FORBIDDEN)
    try:
        if path==BASE:return h._send_json({'ok':True,'drafts':records()})
        key=query.get('key',[''])[0]
        if path==BASE+'/preview':
            records(key)  # validate draft and key before returning private page
            page=Path(__file__).with_name('hosted_preview.html')
            return h._send_bytes(page.read_bytes(),'text/html; charset=utf-8')
        if path==BASE+'/detail':return h._send_json({'ok':True,'draft':detail(key)})
        if path==BASE+'/asset':
            p,mime=asset(key,query.get('asset',[''])[0]);return h._send_cached_media_file(p,mime,disable_cache=True)
        return h._send_json({'ok':False,'error':'Not found'},HTTPStatus.NOT_FOUND)
    except LookupError:return h._send_json({'ok':False,'error':'Hosted draft or media not found'},HTTPStatus.NOT_FOUND)
    except (OSError,ValueError,sqlite3.Error,KeyError):return h._send_json({'ok':False,'error':'Local hosted draft could not be read'},HTTPStatus.INTERNAL_SERVER_ERROR)

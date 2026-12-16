"""Publish saved, immutable versions to the separate private Self-Host service."""
import copy, hashlib, http.client, json, os, shutil, tempfile, zipfile
from pathlib import Path
from . import hosted_review as review, hosted_sessions as sessions

MAX_BYTES=300*1024**2
HOST='host.elitetrivia.net'

def make_package(key, destination, expected_revision, expected_saved_revision=None):
    # Existing edit transaction gate ensures a consistent snapshot of saved edits.
    # Media files are immutable and content-addressed; verify each hash while copying.
    with sessions.db():
        draft=review.detail(key)
        if draft['edit_revision']!=expected_revision:raise ValueError('Draft changed in another window; reopen it before publishing')
        if expected_saved_revision is not None and draft['saved_state']['revision']!=expected_saved_revision:raise ValueError('Saved draft or picture layout changed; refresh the draft before publishing')
        data=copy.deepcopy(draft['manifest']); data['title']=draft['title']
        data['picture_layout_v1']=draft['picture_layout']
        row=review.records(key); folder=review.edit_folder(row)
        refs=set()
        def collect(x):
            if isinstance(x,dict):
                if 'stream' in x and 'file' in x:refs.add(x['stream'])
                for v in x.values():collect(v)
            elif isinstance(x,list):
                for v in x:collect(v)
        collect(data['slides'])
        assets=data['assets']; sources={}
        # Drop orphan assets left by replaced audio/video; keep all actual references.
        data['assets']={i:assets[i] for i in sorted(refs)};data['unreferenced_media']=[]
        for i,a in data['assets'].items():
            p,_=review.asset(key,i);sources[i]=p
            a['file']=f'media/{i}.{a["type"]}'
        def rewrite(x):
            if isinstance(x,dict):
                if 'stream' in x and 'file' in x:x['file']=data['assets'][x['stream']]['file']
                for v in x.values():rewrite(v)
            elif isinstance(x,list):
                for v in x:rewrite(v)
        rewrite(data['slides'])
    raw=json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    size=len(raw)+sum(a['size'] for a in data['assets'].values())
    if size>MAX_BYTES-1024*1024:raise ValueError('Saved game exceeds 300 MiB publication limit')
    if shutil.disk_usage(destination.parent).free<size+64*1024**2:raise ValueError('Insufficient temporary disk space')
    with zipfile.ZipFile(destination,'w',compression=zipfile.ZIP_STORED) as z:
        z.writestr('hosted_media_review.json',raw)
        for i,a in data['assets'].items():
            sha=hashlib.sha256();count=0
            with sources[i].open('rb') as src,z.open(a['file'],'w') as dst:
                while chunk:=src.read(1024*1024):sha.update(chunk);count+=len(chunk);dst.write(chunk)
            if count!=a['size'] or sha.hexdigest()!=a['sha256']:raise ValueError('Saved media changed or is corrupted; publish stopped')
    return 'hosted-'+hashlib.sha256(raw).hexdigest()

def call(action,payload):
    token=os.environ.get('ELITE_SELF_HOST_PUBLISH_KEY','')
    if len(token)<32:raise ValueError('Self-Host publishing is not configured by the administrator')
    conn=http.client.HTTPSConnection(HOST,timeout=180)
    try:
        headers={'Authorization':'Bearer '+token,'X-Elite-Publish-Action':action,'Content-Type':'application/json'}
        if action=='publish':
            headers['Content-Type']='application/zip';headers['Content-Length']=str(payload.stat().st_size)
            with payload.open('rb') as f:conn.request('POST','/internal/builder-publish',body=f,headers=headers)
        else:conn.request('POST','/internal/builder-publish',body=json.dumps(payload).encode(),headers=headers)
        response=conn.getresponse(); raw=response.read(65537)
        if len(raw)>65536:raise ValueError('Invalid Self-Host response')
        try:j=json.loads(raw)
        except ValueError:raise ValueError('Self-Host transfer did not return a valid response; check status before retrying') from None
        if response.status!=200 or not j.get('ok'):raise ValueError('Self-Host: '+str(j.get('error','Request failed'))[:180])
        return j
    finally:conn.close()

def perform(p):
    action=p.get('action')
    if action=='publish':
        with tempfile.TemporaryDirectory(prefix='elite-hosted-publish-') as folder:
            target=Path(folder)/'game.zip';key=make_package(p.get('key',''),target,p.get('expected_edit_revision'),p.get('expected_saved_revision'))
            result=call('publish',target)
            if result.get('game_key')!=key:raise ValueError('Self-Host version fingerprint mismatch')
            return result
    if action=='start':return call('start',{'game_key':p.get('game_key'),'hours':p.get('hours')})
    if action=='status':return call('status',{})
    if action=='end':return call('end',{'event_id':p.get('event_id')})
    raise ValueError('Invalid hosted publication action')

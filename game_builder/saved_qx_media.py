"""Saved ordinary question MP3s; preserve master playback settings."""
import hashlib, math, shutil, struct
from pathlib import Path
from . import weekly_media as wm

# Verified against the approved 56C3 slide graph and unique embedded MP3 streams.
MASTER_56C3_TIMER_OVERRIDES = {"R4Q3": "9c728948b52", "R4Q4": "ba333509a8b"}

def stage(draft, folder, asset_lookup, sample_slot=None):
    folder=Path(folder); manifest=draft['manifest']; result=[]; total=0
    for index,q in enumerate(manifest['slots']):
        slot=q['slot']
        if slot in ('R3Q2','R3Q4','R4Q2','R4Q5','R4Q6'):continue
        edit=draft['question_edits'].get(str(index),{}).get('media',{}).get('question:mp3')
        if edit is None and slot!=sample_slot:continue
        slide=next(s for s in manifest['slides'] if s['slide']==q['slides']['question'])
        items=[i for i in slide['items'] if i['class']=='IQLib.SoundItem' and i.get('assets',{}).get('m_binaryProxy',{}).get('stream')]
        if len(items)!=1:raise ValueError(slot+': ambiguous saved timer sound; review manually')
        ident=items[0]['assets']['m_binaryProxy']['stream']
        if edit is not None and ident!=edit['id']:raise ValueError(slot+': saved MP3 selection mismatch')
        entry=manifest['assets'][ident]; source,mime=asset_lookup(draft['draft_key'],ident)
        if mime!='audio/mpeg' or entry['type']!='mp3' or not 4096<=entry['size']<=32*1024**2:raise ValueError(slot+': unsupported MP3 size or type')
        total+=entry['size']
        if total>64*1024**2:raise ValueError('Selected MP3 total exceeds 64 MiB; finish remaining songs manually')
        dest=folder/(slot+'.mp3'); shutil.copyfile(source,dest)
        with dest.open('rb') as h: digest=hashlib.file_digest(h,'sha256').hexdigest()
        if dest.stat().st_size!=entry['size'] or (entry.get('sha256') and digest!=entry['sha256']):raise ValueError(slot+': saved MP3 integrity mismatch')
        result.append({'slot':slot,'path':str(dest),'sha256':digest})
    return result

def embed(path, selections):
    from . import sheet_qx_font as f, saved_qx_growth as growth
    engine=f.qx_engine
    if not selections:return []
    raw,p,slides=f.parse(path);groups=f.groups(p,slides)
    def sounds(slide):
        col=p.resolve(slide['Slide+m_slideItems']);return [o for o in (p.resolve(x) for x in p.resolve(col['_items'])[:col['_size']]) if o['_class']=='IQLib.SoundItem']
    def ids(o):
        proxy=p.resolve(o.get('m_binaryProxy'))
        return {p.resolve(proxy.get(k)) for k in ('m_id','m_sharedId')} if isinstance(proxy,dict) else set()
    before=growth.inventory(path,engine); expected=dict(before); done=[]; targets=set()
    for selection in selections:
        slot=selection['slot']
        betting=slot in wm.ROULETTE_STREAMS
        main=slot[:-1] if betting else slot
        if main in ('R3Q2','R3Q4','R4Q2','R4Q5','R4Q6') or main not in groups:raise ValueError('Unsupported timer MP3 slot')
        if betting and len(groups[main])!=3:raise ValueError('Unexpected Roulette slide sequence')
        # 56C3 differs from the legacy August timer map at these two ordinary slots.
        target=wm.ROULETTE_STREAMS[slot] if betting else MASTER_56C3_TIMER_OVERRIDES.get(main, engine.MAIN_AUDIO_STREAMS[main])
        matches=[o for o in sounds(groups[main][1 if betting else -1]) if target in ids(o)]
        if len(matches)!=1:raise ValueError(slot+': master timer stream mapping did not match')
        uses=[(s['_id'],o['_id']) for s in slides for o in sounds(s) if target in ids(o)]
        if len(uses)!=1 or target in targets:raise ValueError(slot+': shared timer stream; manual replacement required')
        targets.add(target)
        hits=[k for k,v in expected.items() if v[0]==target]
        if len(hits)!=1:raise ValueError(slot+': ambiguous embedded stream')
        k=hits[0]; old=expected[k][1]; payload=Path(selection['path']).read_bytes()
        if not 4096<=len(payload)<=32*1024**2 or not (payload.startswith(b'ID3') or payload[:2] in (b'\xff\xfb',b'\xff\xf3',b'\xff\xf2')):raise ValueError(slot+': invalid MP3')
        digest=hashlib.sha256(payload).hexdigest()
        if digest!=selection['sha256']:raise ValueError(slot+': staged MP3 changed')
        with Path(path).open('rb') as h:ss=1<<struct.unpack_from('<H',h.read(32),30)[0]
        if math.ceil(len(payload)/ss)>math.ceil(old/ss):
            data=bytearray(Path(path).read_bytes());growth.grow_regular(data,target,payload,engine);Path(path).write_bytes(data);del data
        else:engine.replace_stream_resized_in_place(path,target,payload)
        expected[k]=(target,len(payload),digest);done.append(slot)
    if growth.inventory(path,engine)!=expected:raise ValueError('MP3 stream integrity verification failed')
    print('PASS: selected timer MP3 streams verified:',', '.join(done),flush=True)
    return done

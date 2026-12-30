"""Saved ordinary question MP3s; preserve master playback settings."""
import hashlib, math, os, shutil, struct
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

# Weekly uploads only: read Layer III frame lengths without external dependencies.
# The legacy saved-draft exporter (no start_ms metadata) remains unchanged.
def mp3_duration_ticks(data):
    """Return encoded audio duration in 100-ns ticks, or None if not measurable."""
    pos=0; end=len(data); samples={}; frames=0
    if data[:3]==b'ID3':
        if end<10 or any(x>=128 for x in data[6:10]):return None
        size=0
        for x in data[6:10]:size=(size<<7)|x
        pos=10+size+(10 if data[3]==4 and data[5]&16 else 0)
    # Common trailing ID3v1 and APEv2 tags are not audio frames.
    if end>=128 and data[end-128:end-125]==b'TAG':end-=128
    if end>=32 and data[end-32:end-24]==b'APETAGEX':
        size=struct.unpack_from('<I',data,end-20)[0]
        if not 32<=size<=end-pos:return None
        end-=size
        if end>=32 and data[end-32:end-24]==b'APETAGEX':end-=32
    rates=(44100,48000,32000)
    high=(0,32,40,48,56,64,80,96,112,128,160,192,224,256,320,0)
    low=(0,8,16,24,32,40,48,56,64,80,96,112,128,144,160,0)
    while pos+4<=end:
        h=struct.unpack_from('>I',data,pos)[0]
        version=(h>>19)&3; layer=(h>>17)&3; rate=(h>>10)&3; bit=(h>>12)&15
        if h>>21!=0x7ff or version==1 or layer!=1 or rate==3 or bit in (0,15):
            # Accept small all-zero padding, but never guess through broken frames.
            if frames and end-pos<=4096 and not any(data[pos:end]):break
            return None
        hz=rates[rate]//(1 if version==3 else 2 if version==2 else 4)
        kbps=(high if version==3 else low)[bit]
        length=(144000 if version==3 else 72000)*kbps//hz+((h>>9)&1)
        if length<4 or pos+length>end:return None
        samples[hz]=samples.get(hz,0)+(1152 if version==3 else 576)
        frames+=1;pos+=length
    if not frames or (pos<end and any(data[pos:end])):return None
    return round(sum(n/hz for hz,n in samples.items())*10_000_000)


def weekly_timing(data, start_ms, old, slot):
    if type(start_ms) is not int or not 0<=start_ms<=3_600_000:
        raise ValueError(slot+': invalid saved music start')
    duration=mp3_duration_ticks(data)
    start=start_ms*10_000
    if duration is None:
        # Do not reject previously accepted uploads solely because a tag/format
        # cannot be measured. Default to zero start; preserve existing end data.
        if start:raise ValueError(slot+': cannot verify custom start for this MP3; reset start or re-encode file')
        print('NOTICE:',slot,'MP3 duration not measurable; start reset, existing end/duration retained.',flush=True)
        return {'_start':0,'_replayStart':0}
    if not 0<=start<duration:raise ValueError(slot+': selected music start is outside the MP3')
    return {'_start':start,'_duration':duration,'_end':duration,
            '_replayStart':start,'_replayEnd':duration}


def patch_weekly_timing(path, changes, expected, f, growth):
    """Modify only five existing TimeSpan fields on selected SoundItems."""
    if not changes:return
    class TimingParser(f.FontParser):
        def obj(self,oid,name,names,types):
            obj={'_id':oid,'_class':name};self.ob[oid]=obj
            for n,(t,x) in zip(names,types):
                start=self.p;self.stack.append((name,n,start))
                obj[n]=self.prim(x) if t==0 else self.rec()
                self.stack.pop()
                if t==0 and x in (6,8,11,12):self.fields[oid,n]=(start,self.p,x)
            return obj
    engine=f.qx_engine;raw=engine.extract_stream(path,'slides');p=TimingParser(raw);p.run()
    output=bytearray(raw)
    for oid, fields in changes.items():
        obj=p.ob[oid]
        if obj['_class']!='IQLib.SoundItem':raise ValueError('Unexpected audio metadata target')
        for name,value in fields.items():
            if name not in ('_start','_duration','_end','_replayStart','_replayEnd'):
                raise ValueError('Unexpected timing field')
            a,b,t=p.fields[oid,name]
            if t!=12 or b-a!=8 or struct.unpack_from('<q',raw,a)[0]!=obj[name]:
                raise ValueError('Unexpected audio timing field encoding')
            struct.pack_into('<q',output,a,value);obj[name]=value
    after=TimingParser(bytes(output));after.run()
    if not f.same_graph(p.ob,after.ob):raise ValueError('Unexpected audio metadata graph change')
    if output==raw:return
    hits=[k for k,v in expected.items() if v[0].casefold()=='slides']
    if len(hits)!=1:raise ValueError('Ambiguous slides stream')
    k=hits[0];verified=dict(expected);verified[k]=(expected[k][0],len(output),hashlib.sha256(output).hexdigest())
    dest=Path(path).with_suffix('.music-timing-temp.qx')
    if dest.exists():raise ValueError('Temporary timing file already exists')
    try:
        engine.replace_stream_same_size(path,dest,'slides',bytes(output))
        if growth.inventory(dest,engine)!=verified:raise ValueError('Audio timing stream verification failed')
        os.replace(dest,path)
    finally:dest.unlink(missing_ok=True)
    print('PASS: selected MP3 timing verified; all unrelated objects and streams unchanged',flush=True)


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
    before=growth.inventory(path,engine); expected=dict(before); done=[]; targets=set(); timing={}
    for selection in selections:
        slot=selection['slot']
        if slot in wm.WAGER_STREAMS:
            main='R4Q6'
            if 'start_ms' not in selection or len(groups.get(main,[]))!=4:raise ValueError('Unexpected weekly Final Wager selection or slide sequence')
            slide_index,target=wm.WAGER_STREAMS[slot]
        elif slot in wm.SPECIAL_MUSIC:
            main=slot
            if 'start_ms' not in selection or len(groups.get(main,[]))!=(3 if main=='R3Q2' else 2):raise ValueError('Unexpected weekly special-media song or slide sequence')
            slide_index,target=-1,wm.SPECIAL_MUSIC[slot]
        else:
            betting=slot in wm.ROULETTE_STREAMS
            main=slot[:-1] if betting else slot
            if main in ('R3Q2','R3Q4','R4Q2','R4Q5','R4Q6') or main not in groups:raise ValueError('Unsupported timer MP3 slot')
            if betting and len(groups[main])!=3:raise ValueError('Unexpected Roulette slide sequence')
            # 56C3 differs from the legacy August timer map at these two ordinary slots.
            target=wm.ROULETTE_STREAMS[slot] if betting else MASTER_56C3_TIMER_OVERRIDES.get(main, engine.MAIN_AUDIO_STREAMS[main])
            slide_index=1 if betting else -1
        matches=[o for o in sounds(groups[main][slide_index]) if target in ids(o)]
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
        if 'start_ms' in selection:
            sound=matches[0];timing[sound['_id']]=weekly_timing(payload,selection['start_ms'],sound,slot)
        with Path(path).open('rb') as h:ss=1<<struct.unpack_from('<H',h.read(32),30)[0]
        if math.ceil(len(payload)/ss)>math.ceil(old/ss):
            data=bytearray(Path(path).read_bytes());growth.grow_regular(data,target,payload,engine);Path(path).write_bytes(data);del data
        else:engine.replace_stream_resized_in_place(path,target,payload)
        expected[k]=(target,len(payload),digest);done.append(slot)
    if growth.inventory(path,engine)!=expected:raise ValueError('MP3 stream integrity verification failed')
    patch_weekly_timing(path,timing,expected,f,growth)
    print('PASS: selected timer MP3 streams verified:',', '.join(done),flush=True)
    return done

# Weekly R3Q2 movie only. No decoder or external process needed on the server.
# Validate bounded ISO-BMFF headers, duration and a single video track; actual
# codec compatibility and the retained master thumbnail must be checked in Studio.
def movie_metadata(data):
    import math
    from . import weekly_media as wm
    if not 4096<=len(data)<=wm.MAX_MOVIE:raise ValueError('R3Q2: MP4 must be 4 KiB to 64 MiB')
    def boxes(a,b):
        count=0
        while a<b:
            count+=1
            if count>10000 or b-a<8:raise ValueError('R3Q2: invalid MP4 box list')
            size,kind=struct.unpack_from('>I4s',data,a);head=8
            if size==1:
                if b-a<16:raise ValueError('R3Q2: truncated MP4 box')
                size=struct.unpack_from('>Q',data,a+8)[0];head=16
            elif size==0:size=b-a
            if not head<=size<=b-a:raise ValueError('R3Q2: invalid MP4 box size')
            yield kind,a+head,a+size;a+=size
    def one(seq,kind):
        vals=[(a,b) for k,a,b in seq if k==kind]
        if len(vals)!=1:raise ValueError('R3Q2: missing/ambiguous '+kind.decode('ascii')+' box')
        return vals[0]
    top=list(boxes(0,len(data)));one(top,b'ftyp');ma,mb=one(top,b'moov')
    if not any(k==b'mdat' and b>a for k,a,b in top) or any(k==b'moof' for k,_,_ in top):raise ValueError('R3Q2: choose a non-fragmented MP4 with media data')
    moov=list(boxes(ma,mb));a,b=one(moov,b'mvhd')
    if b-a<20:raise ValueError('R3Q2: invalid movie header')
    ver=data[a]
    if ver==0:hz,ticks=struct.unpack_from('>II',data,a+12)
    elif ver==1 and b-a>=32:hz,ticks=struct.unpack_from('>IQ',data,a+20)
    else:raise ValueError('R3Q2: unsupported movie header')
    if not hz or not ticks or ticks/hz>3600:raise ValueError('R3Q2: invalid MP4 duration')
    duration=math.ceil(ticks*1000/hz);tracks=[]
    for kind,a,b in moov:
        if kind!=b'trak':continue
        track=list(boxes(a,b));ma,mb=one(track,b'mdia');mdia=list(boxes(ma,mb));ha,hb=one(mdia,b'hdlr')
        if hb-ha<12:raise ValueError('R3Q2: invalid track handler')
        if data[ha+8:ha+12]!=b'vide':continue
        ta,tb=one(track,b'tkhd');v=data[ta] if tb>ta else -1
        off=76 if v==0 else 88 if v==1 else -1
        if off<0 or tb-ta<off+8:raise ValueError('R3Q2: invalid video track header')
        w,h=struct.unpack_from('>II',data,ta+off)
        # Normal, non-rotated display dimensions only; no guessing about transforms.
        matrix=struct.unpack_from('>9i',data,ta+off-36)
        if matrix!=(65536,0,0,0,65536,0,0,0,1073741824):raise ValueError('R3Q2: rotated/transformed clip; re-encode as a normal MP4')
        if w%65536 or h%65536 or not 1<=w//65536<=4096 or not 1<=h//65536<=4096:raise ValueError('R3Q2: unsupported video dimensions')
        tracks.append((w//65536,h//65536))
    if len(tracks)!=1:raise ValueError('R3Q2: choose a single-video-track MP4')
    return (*tracks[0],duration)


def stage_movie(h, entry, folder, read_exact):
    if entry is None:return None
    from . import weekly_media as wm
    if not isinstance(entry,dict) or set(entry)!={'size'} or type(entry['size']) is not int or not 4096<=entry['size']<=wm.MAX_MOVIE:raise ValueError('Invalid R3Q2 movie upload')
    target=Path(folder)/'R3Q2.mp4'
    with target.open('xb') as out:read_exact(h,entry['size'],out)
    payload=target.read_bytes();movie_metadata(payload)
    return {'path':str(target),'sha256':hashlib.sha256(payload).hexdigest()}


def embed_movie(path, selection):
    if selection is None:return False
    import uuid, math
    from . import sheet_qx_font as f, saved_qx_growth as growth, saved_qx_mapping as mapping
    engine=f.qx_engine;target='2cba7f17bd3'
    payload=Path(selection['path']).read_bytes();w,h,ms=movie_metadata(payload)
    digest=hashlib.sha256(payload).hexdigest()
    if digest!=selection['sha256']:raise ValueError('R3Q2: staged movie changed')
    raw=engine.extract_stream(path,'slides');p=mapping.MappingParser(raw);root=p.run()
    col=p.resolve(root['m_slides']);slides=[p.resolve(x) for x in p.resolve(col['_items'])[:col['_size']]];groups=f.groups(p,slides)
    def videos(slide):
        c=p.resolve(slide['Slide+m_slideItems']);return [o for o in (p.resolve(x) for x in p.resolve(c['_items'])[:c['_size']]) if o['_class']=='IQLib.VideoItem']
    def video_id(o):return p.resolve(p.resolve(o['m_videoProxy'])['m_id'])
    if len(groups['R3Q2'])!=3:raise ValueError('R3Q2: unexpected movie slide sequence')
    candidates=[o for o in videos(groups['R3Q2'][1]) if video_id(o)==target]
    if len(candidates)!=1 or sum(video_id(o)==target for s in slides for o in videos(s))!=1:raise ValueError('R3Q2: unique movie mapping not found')
    o=candidates[0];oid=o['_id']
    if p.resolve(o['_storageType'])['value__']!=0 or p.resolve(o['_mediaPlayerSource'])['value__']!=0 or o['_isSlideBackground'] or o['_replay'] or o['_start']!=0 or o['_duration']!=0 or o['_speed']!=100:raise ValueError('R3Q2: unsupported master movie settings')
    proxies=[v for v in p.ob.values() if isinstance(v,dict) and v.get('_class') in ('IQLib.BinaryProxy','IQLib.BitmapProxy') and target in (p.resolve(v.get('m_id')),p.resolve(v.get('m_sharedId')))]
    if len(proxies)!=1:raise ValueError('R3Q2: shared movie stream')
    buf=bytearray(raw)
    for key,value,typ,fmt in [('_videoWidth',w,8,'<i'),('_videoHeight',h,8,'<i'),('_videoLenghtMs',ms,9,'<q'),('_end',ms*10000,12,'<q'),('_replayEnd',min(o['_replayEnd'],ms*10000),12,'<q')]:
        a,b,t,x=p.member_spans[oid,key]
        if (t,x)!=(0,typ) or b-a!=struct.calcsize(fmt) or struct.unpack_from(fmt,raw,a)[0]!=o[key]:raise ValueError('R3Q2: unexpected video metadata field')
        struct.pack_into(fmt,buf,a,value);o[key]=value
    # Use unique embedded cache name. Do not retain the original local path.
    # Keep serialized string sizes identical and verify the complete graph.
    name=str(uuid.uuid4())+'.mp4'
    for key in ('_tempDirFile','_videoPath'):
        a,b,t,x=p.member_spans[oid,key]
        if raw[a]!=6:raise ValueError('R3Q2: unexpected video filename record')
        sid=struct.unpack_from('<i',raw,a+1)[0];sa,sb=p.string_spans[sid];old=p.resolve(o[key])
        if (sa,sb)!=(a+5,b) or any(i==sid for _,_,i in p.ref_spans) or not old.isascii() or len(old)<len(name):raise ValueError('R3Q2: unsupported/shared filename')
        value=('V'*(len(old)-len(name)))+name;encoded=engine.payload(value)
        if len(encoded)!=sb-sa:raise ValueError('R3Q2: filename length mismatch')
        buf[sa:sb]=encoded;p.ob[sid]=value;o[key]=value
    after=mapping.MappingParser(bytes(buf));after.run()
    if not f.same_graph(p.ob,after.ob):raise ValueError('R3Q2: unexpected movie graph changes')
    before=growth.inventory(path,engine);expected=dict(before)
    hits=[k for k,v in before.items() if v[0]==target];slides_keys=[k for k,v in before.items() if v[0].casefold()=='slides']
    if len(hits)!=1 or len(slides_keys)!=1 or before[hits[0]][1]<4096:raise ValueError('R3Q2: invalid stream inventory')
    k=hits[0];sk=slides_keys[0];old=before[k][1]
    with Path(path).open('rb') as stream:ss=1<<struct.unpack_from('<H',stream.read(32),30)[0]
    if math.ceil(len(payload)/ss)>math.ceil(old/ss):
        data=bytearray(Path(path).read_bytes());growth.grow_regular(data,target,payload,engine);Path(path).write_bytes(data);del data
    else:engine.replace_stream_resized_in_place(path,target,payload)
    expected[k]=(target,len(payload),digest)
    if growth.inventory(path,engine)!=expected:raise ValueError('R3Q2: movie stream verification failed')
    expected[sk]=(before[sk][0],len(buf),hashlib.sha256(buf).hexdigest())
    dest=Path(path).with_suffix('.movie-temp.qx')
    if dest.exists():raise ValueError('R3Q2: temporary movie path exists')
    try:
        engine.replace_stream_same_size(path,dest,'slides',bytes(buf))
        if growth.inventory(dest,engine)!=expected:raise ValueError('R3Q2: movie metadata verification failed')
        os.replace(dest,path)
    finally:dest.unlink(missing_ok=True)
    print('PASS: R3Q2 movie bytes, dimensions, duration, cache filename and unrelated streams verified',flush=True)
    return True

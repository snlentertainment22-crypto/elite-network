"""Validated CFB stream growth and inventory helpers."""
import sys, struct, hashlib, tempfile, math, collections
from pathlib import Path
FREE, END, FAT, DIF = 0xffffffff, 0xfffffffe, 0xfffffffd, 0xfffffffc

def require(ok,msg):
    if not ok: raise ValueError(msg)

def sector_count(data, ss):
    # Real QX saves may omit the unused tail of their last physical sector.
    # Count that sector, but never treat missing logical bytes as valid data.
    require(ss in (512,4096) and len(data)>=ss,'Unsupported container header')
    return (len(data)+ss-1)//ss-1

def grow_regular(data, name, payload, engine):
    # Append only; retain all existing allocations, directory tree and stream IDs.
    ss=1<<struct.unpack_from('<H',data,30)[0]
    require(ss in (512,4096) and len(data)>=ss,'Unsupported container alignment')
    require(struct.unpack_from('<I',data,56)[0]==4096,'Unexpected mini-stream cutoff')
    n=sector_count(data,ss); per=ss//4
    nf,firstdir=struct.unpack_from('<II',data,44)
    firstdif,nd=struct.unpack_from('<II',data,68)
    def off(s):
        require(0<=s<sector_count(data,ss),f'Sector {s} outside file'); return (s+1)*ss
    fs=[v for v in struct.unpack_from('<109I',data,76) if v!=FREE]
    ds=[]; sid=firstdif
    for _ in range(nd):
        require(sid not in ds,'DIFAT loop'); ds.append(sid)
        vals=struct.unpack_from(f'<{per}I',data,off(sid));fs.extend(v for v in vals[:-1] if v!=FREE);sid=vals[-1]
    require(len(fs)==nf and len(set(fs+ds))==nf+nd and (not nd or sid==END),'Invalid FAT inventory')
    fat=[]
    for s in fs: fat.extend(struct.unpack_from(f'<{per}I',data,off(s)))
    require(len(fat)>=n and all(fat[s]==FAT for s in fs) and all(fat[s]==DIF for s in ds),'Invalid FAT markers')
    def chain(s):
        out=[];seen=set()
        while s!=END:
            require(0<=s<n and s not in seen,'Invalid sector chain');seen.add(s);out.append(s);s=fat[s]
        return out
    dirs=chain(firstdir); require(all(off(s)+ss<=len(data) for s in dirs),'Truncated directory sector')
    db=b''.join(data[off(s):off(s)+ss] for s in dirs)
    hits=[]
    for i in range(0,len(db),128):
        ent=db[i:i+128];ln=struct.unpack_from('<H',ent,64)[0]
        if ent[66]==2 and 2<=ln<=64 and ent[:ln-2].decode('utf-16le').casefold()==name.casefold():hits.append((i,struct.unpack_from('<I',ent,116)[0],struct.unpack_from('<Q',ent,120)[0]))
    require(len(hits)==1,'Stream must exist exactly once');di,start,oldsize=hits[0]
    old=chain(start);require(oldsize>=4096 and len(payload)>oldsize and len(old)==math.ceil(oldsize/ss),'Expected growing regular stream')
    require(off(old[-1])+oldsize-(len(old)-1)*ss<=len(data),'Missing logical bytes in original slides stream')
    extra=math.ceil(len(payload)/ss)-len(old);require(extra>0,'Test must allocate sectors')
    # Calculate new FAT and DIFAT counts including their own storage sectors.
    af=ad=0
    while True:
        total=n+extra+af+ad
        newaf=max(af, math.ceil(total/per)-nf)
        newad=max(ad, math.ceil(max(0,nf+newaf-109)/(per-1))-nd)
        if (af,ad)==(newaf,newad):break
        af,ad=newaf,newad
    require(n+extra+af+ad<0xfffffffa,'Container too large')
    # Complete only unused final-sector padding, AFTER the original's logical
    # stream bytes were verified by inventory(). New allocations start after it.
    pad=(-len(data))%ss
    data.extend(b'\0'*(pad+(extra+af+ad)*ss))
    add=list(range(n,n+extra));fs+=list(range(n+extra,n+extra+af));ds+=list(range(n+extra+af,n+extra+af+ad))
    fat.extend([FREE]*(len(fs)*per-len(fat)))
    require(all(fat[s]==FREE for s in add+fs[nf:]+ds[nd:]),'Unexpected allocation beyond old file')
    links=old+add
    for i,s in enumerate(links):
        fat[s]=links[i+1] if i+1<len(links) else END
        chunk=payload[i*ss:(i+1)*ss];data[off(s):off(s)+ss]=chunk.ljust(ss,b'\0')
    for s in fs:fat[s]=FAT
    for s in ds:fat[s]=DIF
    for i,s in enumerate(fs):struct.pack_into(f'<{per}I',data,off(s),*fat[i*per:(i+1)*per])
    struct.pack_into('<I',data,44,len(fs));struct.pack_into('<II',data,68,ds[0] if ds else END,len(ds))
    struct.pack_into('<109I',data,76,*(fs[:109]+[FREE]*max(0,109-len(fs))))
    rest=fs[109:]
    for i,s in enumerate(ds):
        values=rest[i*(per-1):(i+1)*(per-1)];values += [FREE]*(per-1-len(values));values.append(ds[i+1] if i+1<len(ds) else END)
        struct.pack_into(f'<{per}I',data,off(s),*values)
    struct.pack_into('<Q',data,off(dirs[di//ss])+di%ss+120,len(payload))
    return extra,af,ad

def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def inventory(path,engine):
    data,ss,fs,fat,_,dir_chain,entries=engine._cfb_fat_details(path)
    result={}
    n=sector_count(data,ss)
    ms=1<<struct.unpack_from('<H',data,32)[0]
    cutoff,firstmini,nmini=struct.unpack_from('<III',data,56)
    require(ms==64 and cutoff==4096,'Unsupported mini-stream format')
    require(len(fat)>=n,'FAT does not cover file')
    require(all(0<=sid<n and (sid+2)*ss<=len(data) for sid in dir_chain+fs),'Truncated directory/FAT sector')
    roots=[e for e in entries if e[2]==5]
    require(len(roots)==1,'Expected one root storage')
    _,_,_,rootstart,rootsize=roots[0]
    def regular_chunks(start,size,label):
        if not size:return
        sid=start; seen=set();left=size
        for _ in range((size+ss-1)//ss):
            require(0<=sid<n and sid not in seen,f'Invalid regular sector {sid} in {label}; physical sectors={n}')
            seen.add(sid)
            count=min(left,ss);off=(sid+1)*ss
            chunk=data[off:off+count]
            require(len(chunk)==count,f'Truncated logical stream {label!r}: sector {sid}, need {count}, have {len(chunk)}')
            yield chunk
            left-=count;sid=fat[sid]
        require(left==0 and sid==END,f'Invalid regular chain termination: {label}')
    root=b''.join(regular_chunks(rootstart,rootsize,'root mini-stream'))
    mf=b''.join(regular_chunks(firstmini,nmini*ss,'mini-FAT'))
    minifat=struct.unpack(f'<{len(mf)//4}I',mf)
    for idx,name,typ,start,size in entries:
        if typ!=2:continue
        h=hashlib.sha256()
        if size==0:
            pass
        elif size<cutoff:
            seen=set();sid=start;left=size
            for _ in range((size+ms-1)//ms):
                require(0<=sid<len(minifat) and sid not in seen,'Invalid mini-sector chain: '+name)
                seen.add(sid);count=min(left,ms)
                chunk=root[sid*ms:sid*ms+count]
                require(len(chunk)==count,'Truncated mini-stream: '+name)
                h.update(chunk);left-=count;sid=minifat[sid]
            require(left==0 and sid==END,'Invalid mini-stream termination: '+name)
        else:
            for chunk in regular_chunks(start,size,name):h.update(chunk)
        result[idx]=(name,size,h.hexdigest())
    print(f'Inventory verified: {len(result)} streams; file bytes={len(data)}; sector size={ss}; final partial bytes={len(data)%ss}',flush=True)
    return result

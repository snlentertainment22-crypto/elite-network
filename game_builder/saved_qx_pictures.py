import argparse, copy, hashlib, math, shutil, struct, sys
from pathlib import Path
from io import BytesIO
from PIL import Image, ImageOps, PngImagePlugin
from . import sheet_qx_font as f, saved_qx_growth as growth, weekly_media as wm
SPECIAL={'R3Q2','R3Q4','R4Q2','R4Q5','R4Q6'}
SLOTS=[f'R{r}Q{q}' for r in range(1,5) for q in range(1,7) if f'R{r}Q{q}' not in SPECIAL]
KEYS=['SlideItem+m_'+k for k in ('left','top','width','height')]
def rect(o):return tuple(o[k] for k in KEYS)
def fit(slide,p,size):
    answers=[a for a in map(p.resolve,p.resolve(slide['Slide+m_answers'])) if a[KEYS[2]]>0 and a[KEYS[3]]>0]
    key=p.resolve(slide['m_correctAnswer']); correct=next(a for a in answers if a['m_nAnswer']==ord(key)-64)
    cx=rect(correct)[0]+rect(correct)[2]/2
    other=[rect(a) for a in answers if (rect(a)[0]+rect(a)[2]/2<800)!=(cx<800)]
    if len(other)!=len(answers)//2:raise ValueError('Unexpected answer columns')
    # 1600 x 900 master. Keep the entire opposite half available beneath the
    # question and allow the image to use the space under the last answer.
    # Mirror the bounds, preserve the question and correct-answer columns.
    question=rect(p.resolve(slide['Slide+m_question']))
    x,right=(815,1585) if cx<800 else (15,785)
    y=max(question[1]+question[3]+10,min(a[1] for a in other)-5)
    bottom=885
    if bottom<=y:raise ValueError('No safe reference picture area')
    w,h=right-x,bottom-y; iw,ih=size;scale=min(w/iw,h/ih);nw,nh=max(1,round(iw*scale)),max(1,round(ih*scale))
    return x+(w-nw)//2,y+(h-nh)//2,nw,nh

def png(image):
    out=BytesIO();meta=PngImagePlugin.PngInfo();meta.add_text('Comment','Elite reference image '+' '*4096)
    image.save(out,format='PNG',pnginfo=meta);return out.getvalue()

def embed(src, selections):
    import tempfile
    src=Path(src)
    out=src.with_name(src.name+".picture-work")
    if set(selections)-set(SLOTS)-set(wm.SPECIAL_PICTURES):raise ValueError("Unsupported picture slot")
    if src.resolve()==out.resolve() or out.exists():raise ValueError('Choose a new disposable output')
    engine=f.qx_engine;before_sha=growth.sha(src);before=growth.inventory(src,engine);expected=dict(before)
    raw,p,slides=f.parse(src);groups=f.groups(p,slides);growth.require(len(slides)==60,"Unexpected slide count")
    proxies=[o for o in p.ob.values() if isinstance(o,dict) and o.get('_class')=='IQLib.BitmapProxy']; targets={}
    for slot,group in groups.items():
        s=group[-1];c=p.resolve(s['Slide+m_slideItems']);objs=map(p.resolve,p.resolve(c['_items'])[:c['_size']]);pics=[]
        for o in objs:
            cond=p.resolve(o.get('_condition'))
            if o.get('_class')=='IQLib.Shape' and o.get('m_shapeImageProxy') and isinstance(cond,dict) and cond.get('value__')==1:pics.append(o)
        if slot in SPECIAL:continue
        if len(pics)!=1:raise ValueError(slot+': expected exactly one reveal image')
        o=pics[0];proxy=p.resolve(o['m_shapeImageProxy']);name=p.resolve(proxy['m_id']);fp=proxy['_fingerPrint']
        if p.resolve(proxy.get('m_sharedId')) is not None or sum(name in (p.resolve(a.get('m_id')),p.resolve(a.get('m_sharedId'))) for a in proxies)!=1:raise ValueError(slot+': shared image')
        if fp[0]!='ref' or len(p.resolve(fp))!=32 or sum(i==fp[1] for _,_,i in p.ref_spans)!=1:raise ValueError(slot+': shared fingerprint')
        hits=[k for k,v in before.items() if v[0]==name]
        if len(hits)!=1 or before[hits[0]][1]<4096:raise ValueError(slot+': unsupported stream')
        targets[slot]=(s,o,name,fp[1],hits[0])
    if list(targets)!=SLOTS:raise ValueError('Missing slots')
    # Only selected special pictures: leave all unselected master assets alone.
    # Keep the original bounding box and effect settings; fit the new image
    # proportionally into a transparent canvas matching the existing box.
    for slot,name in wm.SPECIAL_PICTURES.items():
        if slot not in selections:continue
        s=groups[slot][-1];c=p.resolve(s['Slide+m_slideItems'])
        objs=[p.resolve(x) for x in p.resolve(c['_items'])[:c['_size']]]
        pics=[o for o in objs if o.get('_class')=='IQLib.Picture' and o.get('m_imageProxy') and p.resolve(p.resolve(o['m_imageProxy'])['m_id'])==name]
        if len(pics)!=1:raise ValueError(slot+': special picture mapping mismatch')
        o=pics[0];proxy=p.resolve(o['m_imageProxy']);fp=proxy['_fingerPrint']
        if p.resolve(proxy.get('m_sharedId')) is not None or sum(name in (p.resolve(a.get('m_id')),p.resolve(a.get('m_sharedId'))) for a in proxies)!=1:raise ValueError(slot+': shared special image')
        if fp[0]!='ref' or len(p.resolve(fp))!=32 or sum(i==fp[1] for _,_,i in p.ref_spans)!=1:raise ValueError(slot+': shared special fingerprint')
        hits=[k for k,v in before.items() if v[0]==name]
        if len(hits)!=1 or before[hits[0]][1]<4096:raise ValueError(slot+': unsupported special picture stream')
        targets[slot]=(s,o,name,fp[1],hits[0])
    buf=bytearray(raw);graph=copy.deepcopy(p.ob); payloads={}
    for i,(slot,(s,o,name,fp,k)) in enumerate(targets.items()):
        im=Image.new('RGBA',(64,64))
        if slot in selections:
            with Image.open(selections[slot]) as incoming:
                if incoming.width*incoming.height>25000000:raise ValueError(slot+': image too large')
                im=ImageOps.exif_transpose(incoming).convert('RGBA')
        im.thumbnail((1000,1000))
        if slot in wm.SPECIAL_PICTURES:
            w,h=rect(o)[2:];scale=min(1,1000/w,1000/h);w,h=max(1,round(w*scale)),max(1,round(h*scale))
            im.thumbnail((w,h),Image.Resampling.LANCZOS)
            canvas=Image.new('RGBA',(w,h));canvas.alpha_composite(im,((w-im.width)//2,(h-im.height)//2));im=canvas
        payload=png(im);digest=hashlib.sha256(payload).digest();a,b=p.array_spans[fp];growth.require(b-a==32,'Invalid fingerprint span');buf[a:b]=digest;graph[fp]=digest
        geometry=rect(o) if slot in wm.SPECIAL_PICTURES else fit(s,p,im.size)
        for key,value in zip(KEYS,geometry):
            a,b,t=p.fields[o['_id'],key];growth.require(t==8 and b-a==4,'Invalid geometry span');struct.pack_into('<i',buf,a,value);graph[o['_id']][key]=value
        payloads[name]=payload;expected[k]=(name,len(payload),digest.hex());print(slot,'SKIP' if slot not in selections else im.size,'->',geometry,flush=True)
    check=f.FontParser(bytes(buf));check.run();growth.require(f.same_graph(graph,check.ob),'Unexpected graph change')
    sk=next(k for k,v in before.items() if v[0].casefold()=='slides');expected[sk]=(before[sk][0],len(buf),hashlib.sha256(buf).hexdigest())
    try:
        engine.replace_stream_same_size(src,out,'slides',bytes(buf))
        for name,payload in payloads.items():
            old=next(v[1] for v in before.values() if v[0]==name)
            with out.open('rb') as h:ss=1<<struct.unpack_from('<H',h.read(32),30)[0]
            if math.ceil(len(payload)/ss)>math.ceil(old/ss):
                data=bytearray(out.read_bytes());growth.grow_regular(data,name,payload,engine);out.write_bytes(data);del data
            else:engine.replace_stream_resized_in_place(out,name,payload)
        growth.require(growth.inventory(out,engine)==expected,'Unexpected stream changes')
        _,p2,_=f.parse(out);growth.require(f.same_graph(graph,p2.ob),'Final graph mismatch');growth.require(growth.sha(src)==before_sha,'Original changed')
    except BaseException:out.unlink(missing_ok=True);raise
    out.replace(src)
    return list(selections)

def refresh(path):
    engine=f.qx_engine
    before=growth.inventory(path,engine)
    raw,p,slides=f.parse(path); groups=f.groups(p,slides)
    thumbs=engine.extract_stream(path,'thumbnails'); ranges=engine._thumbnail_png_ranges(thumbs)
    patched=bytearray(thumbs); count=skips=0
    def val(o,k):return p.resolve(o[k])
    for slot,g in groups.items():
        if slot in SPECIAL:continue
        s=g[-1]; c=val(s,'Slide+m_slideItems'); items=map(p.resolve,val(c,'_items')[:c['_size']])
        pics=[o for o in items if o.get('_class')=='IQLib.Shape' and o.get('m_shapeImageProxy') and val(o,'_condition').get('value__')==1]
        if len(pics)!=1:raise ValueError(slot+': expected one reveal image')
        o=pics[0]; proxy=val(o,'m_shapeImageProxy'); name=val(proxy,'m_id')
        if p.resolve(proxy.get('m_sharedId')) is not None:raise ValueError(slot+': shared image')
        payload=engine.extract_stream(path,name)
        if hashlib.sha256(payload).digest()!=val(proxy,'_fingerPrint'):raise ValueError(slot+': fingerprint mismatch (use H5 test output)')
        with Image.open(BytesIO(payload)) as im: pic=im.convert('RGBA')
        idx=engine.QUESTION_THUMBS[slot]; ci=engine.CATEGORY_THUMBS[slot]
        if slides[idx]['_id']!=s['_id'] or slides[ci]['_id']!=g[0]['_id']:raise ValueError(slot+': thumbnail mapping mismatch')
        a,b=ranges[idx]; ca,cb=ranges[ci]; base=thumbs[ca:cb]
        answers=sorted((a for a in map(p.resolve,val(s,'Slide+m_answers')) if a['SlideItem+m_width']>0 and a['SlideItem+m_height']>0),key=lambda a:a['m_nAnswer'])
        key=ord(val(s,'m_correctAnswer'))-65
        question=val(val(s,'Slide+m_question'),'TextItem+m_text'); category=val(val(g[0],'Slide+m_question'),'TextItem+m_text').splitlines()[1]
        texts=[val(a,'TextItem+m_text') for a in answers]
        img=engine._make_content_thumbnail(base,slot,category,question,texts[key],answers=texts,correct_index=key).convert('RGBA')
        if pic.getchannel('A').getbbox():
            # Match real embedded picture side, retain the correct answer column.
            x,y,w,h=[o['SlideItem+m_'+k] for k in ('left','top','width','height')]
            right=x+w/2>=800
            correct=answers[key]; correct_right=correct['SlideItem+m_left']+correct['SlideItem+m_width']/2>=800
            if right==correct_right:raise ValueError(slot+': picture on correct answer side')
            # Existing thumbnail is a compact editor preview, not a pixel-exact render.
            # Reserve its answer column for the picture, leaving header and correct answer intact.
            box=(82,39,155,88) if right else (5,39,78,88)
            clean=engine._clean_elite_thumbnail_background(Image.open(BytesIO(base)))
            img.paste(clean.crop(box),box[:2]); pic.thumbnail((box[2]-box[0],box[3]-box[1]),Image.Resampling.LANCZOS)
            img.alpha_composite(pic,(box[0]+(box[2]-box[0]-pic.width)//2,box[1]+(box[3]-box[1]-pic.height)//2));count+=1
        else:skips+=1
        rgb=img.convert('RGB')
        # Keep original serialized PNG size; palette compression is a safe fallback.
        for colors in (None,256,128,64,32,16):
            try:
                png=engine._png_with_exact_size(rgb if colors is None else rgb.quantize(colors=colors),b-a);break
            except ValueError:
                if colors==16:raise
        with Image.open(BytesIO(png)) as check:check.verify()
        patched[a:b]=png
        print(slot,'SKIP' if not pic.getchannel('A').getbbox() else 'picture thumbnail',flush=True)
    engine.replace_stream_same_size(path,path,'thumbnails',bytes(patched))
    expected=dict(before); k=next(k for k,v in before.items() if v[0]=='thumbnails');expected[k]=('thumbnails',len(patched),hashlib.sha256(patched).hexdigest())
    if growth.inventory(path,engine)!=expected:raise ValueError('Unrelated stream changed')
    print(f'PASS: {count} picture thumbnails, {skips} skips; all other streams unchanged')
    return count,skips


def stage_sheet(values, folder):
    import base64
    if not isinstance(values,dict) or set(values)-set(SLOTS)-set(wm.SPECIAL_PICTURES):raise ValueError('Invalid picture slots')
    result={};total=0
    for slot,encoded in values.items():
        if not isinstance(encoded,str) or len(encoded)>14*1024**2:raise ValueError('Invalid picture size')
        data=base64.b64decode(encoded,validate=True);total+=len(data)
        if not 0<len(data)<=10*1024**2 or total>20*1024**2:raise ValueError('Reference pictures exceed upload limit')
        dest=Path(folder)/(slot+'.picture');dest.write_bytes(data);result[slot]=str(dest)
    return result

def stage_saved(draft,folder,asset_lookup):
    result={};m=draft['manifest'];total=0
    for q in m['slots']:
        slot=q['slot']
        if slot not in SLOTS:continue
        slide=next(s for s in m['slides'] if s['slide']==q['slides']['question'])
        pics=[i for i in slide['items'] if i.get('class') in ('IQLib.Shape','IQLib.Picture') and i.get('condition_raw')==1 and i.get('assets')]
        if not pics:continue
        if len(pics)!=1:raise ValueError(slot+': ambiguous saved reference picture')
        item=pics[0];asset=item['assets'].get('m_shapeImageProxy') or item['assets'].get('m_imageProxy')
        if not asset:raise ValueError(slot+': missing reference picture asset')
        source,mime=asset_lookup(draft['draft_key'],asset['stream']);source=Path(source)
        size=source.stat().st_size;total+=size
        if mime not in ('image/jpeg','image/png') or not 0<size<=10*1024**2 or total>40*1024**2:raise ValueError(slot+': unsupported saved reference picture')
        dest=Path(folder)/(slot+'.picture');shutil.copyfile(source,dest);result[slot]=str(dest)
    return result

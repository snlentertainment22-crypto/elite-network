"""Conservative QX font sizing; no executable .NET deserialization."""
from pathlib import Path
import os, struct, collections, functools, math
from PIL import ImageFont
from .qx_import_tools import elite_step49b_qx_structured_review as b49
from .qx_import_tools import qx_engine

class FontParser(b49.Parser):
    def __init__(self,data):
        super().__init__(data); self.fields={}; self.string_spans={}; self.ref_spans=[]; self.array_spans={}
    def obj(self,oid,name,names,types):
        obj={'_id':oid,'_class':name}; self.ob[oid]=obj
        for n,(t,x) in zip(names,types):
            start=self.p
            self.stack.append((name,n,start))
            obj[n]=self.prim(x) if t==0 else self.rec()
            self.stack.pop()
            if t==0 and x in (6,8,11):self.fields[oid,n]=(start,self.p,x)
        return obj

    def rec(self):
        start=self.p
        result=super().rec()
        if self.b[start]==6:
            oid=struct.unpack_from('<i',self.b,start+1)[0];self.string_spans[oid]=(start+5,self.p)
        elif self.b[start]==9:
            self.ref_spans.append((start,self.p,result[1]))
        return result
    def arr(self,oid,n,t,x):
        start=self.p; result=super().arr(oid,n,t,x);self.array_spans[oid]=(start,self.p);return result

def parse(path):
    raw=qx_engine.extract_stream(path,'slides'); p=FontParser(raw); root=p.run()
    if root['_class']!='IQLib.SlideStore':raise ValueError('Unsupported QX slide root')
    col=p.resolve(root['m_slides']); slides=[p.resolve(x) for x in p.resolve(col['_items'])[:col['_size']]]
    return raw,p,slides

def groups(p,slides):
    starts=[]
    for i,s in enumerate(slides):
        item=p.resolve(s['Slide+m_question']); text=p.resolve(item['TextItem+m_text']); match=b49.TITLE.match(text)
        if match:starts.append((i,f'R{match[1]}Q{match[2]}'))
    if [key for _,key in starts]!=b49.SLOTS:raise ValueError('Expected 24 ordered QX categories')
    return {key:slides[i:j] for (i,key),j in zip(starts,[i for i,_ in starts[1:]]+[len(slides)])}

def find_font():
    # Do not silently substitute another font: exact Days One only.
    from .builder_scope import current
    private=current()
    if private is not None:
        path=private/'DaysOne-Regular.ttf'
        if path.is_symlink() or not path.is_file():return None
        try:return path if ImageFont.truetype(str(path),16).getname()[0].casefold()=='days one' else None
        except OSError:return None
    dirs=[Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts',Path(os.environ.get('LOCALAPPDATA',''))/'Microsoft/Windows/Fonts']
    for d in dirs:
        if not d.is_dir():continue
        for path in d.iterdir():
            if path.suffix.lower() not in ('.ttf','.otf') or 'days' not in path.name.lower():continue
            try:
                if ImageFont.truetype(str(path),16).getname()[0].casefold()=='days one':return path
            except OSError:pass
    return None

def fit(text,width,height,font_path,ceiling=70,scale=1.0,category=False,avoid_orphan=True):
    # QX's GraphicsUnit.Point is estimated at 96 DPI. Conservative margins
    # account for differences between Pillow and Windows GDI rendering.
    # Never insert line breaks or edit question/answer content.
    @functools.lru_cache(maxsize=64)
    def font(size):return ImageFont.truetype(str(font_path),round(size*96/72/scale))
    best=None
    for size in range(ceiling,29,-1):
        f=font(size); lines=[]; valid=True
        for paragraph in text.splitlines() or ['']:
            line=''
            for word in paragraph.split():
                if f.getlength(word)>width:valid=False;break
                candidate=(line+' '+word).strip()
                if line and f.getlength(candidate)>width:
                    if category:valid=False;break
                    lines.append(line);line=word
                else:line=candidate
            lines.append(line)
            if not valid:break
        if not valid:continue
        ascent,descent=f.getmetrics()
        if (ascent+descent)*len(lines)>height:continue
        orphan=avoid_orphan and not category and len(lines)>1 and len(lines[-1].split())==1 and len(text.split())>3
        candidate=(size,orphan,lines)
        if best is None:best=candidate
        if not orphan:return candidate
    return best

def same_graph(a,b):
    # Parsed sound loudness can be NaN. Compare its binary representation,
    # including NaN payloads and signed zero, rather than ignoring the field.
    if type(a) is not type(b):return False
    if isinstance(a,float):return struct.pack('<d',a)==struct.pack('<d',b)
    if isinstance(a,dict):return a.keys()==b.keys() and all(same_graph(a[k],b[k]) for k in a)
    if isinstance(a,(list,tuple)):return len(a)==len(b) and all(same_graph(x,y) for x,y in zip(a,b))
    return a==b

def apply(path,rows,font_path,categories_only=False):
    raw,p,slides=parse(path); grouped=groups(p,slides); output=bytearray(raw); changes=[]; warnings=[]; targets=[]
    references=collections.Counter()
    for o in p.ob.values():
        if isinstance(o,dict) and 'TextItem+m_font' in o:
            f=p.resolve(o['TextItem+m_font']);references[f['_id']]+=1
    for row in rows:
        slot=row['slot']; group=grouped[slot]
        targets.append((slot,'category',p.resolve(group[0]['Slide+m_question'])))
        if categories_only or row['special']:continue
        # Exact scoring question in standard/roulette/movie groups. Final
        # keypad workflow: preserve instruction/host-scoring slides.
        if slot=='R4Q6':
            if len(group)!=4:raise ValueError('Unexpected Final Wager slide sequence')
            selected=[(group[1],'question'),(group[3],'reveal')]
        else:
            selected=[(group[-1],'question')]
        for s,role in selected:
            question=p.resolve(s['Slide+m_question']);targets.append((slot,role,question))
            if slot!='R4Q6':
                for ref in p.resolve(s['Slide+m_answers']):
                    a=p.resolve(ref)
                    if a['SlideItem+m_width']>0 and a['SlideItem+m_height']>0:targets.append((slot,'answer '+str(a['m_nAnswer']),a))
    seen=set()
    for slot,role,o in targets:
        text=p.resolve(o['TextItem+m_text']);f=p.resolve(o['TextItem+m_font'])
        unit=p.resolve(f['Unit']);old=float(f['Size']);limit=float(o['TextItem+_fontSizeLimit']); ident=o['_id']
        if ident in seen:raise ValueError('Repeated font target')
        seen.add(ident)
        if f['Name']!='Days One' or unit['value__']!=2 or references[f['_id']]!=1 or p.resolve(f['Style'])['value__']!=0:
            warnings.append(f'{slot} {role}: unsupported/shared font; unchanged');continue
        w=o['SlideItem+m_width'];h=o['SlideItem+m_height'];indent=max(0,o.get('TextItem+m_indent',0),o.get('_labelsize',0) if role.startswith('answer') else 0)
        if role=='category':
            # Studio visual calibration, Dec 15: extra-line layouts fit 65pt
            # where the previous estimate returned 53-55. Still shrink for long text.
            extra_heading = slot in ('R3Q4','R4Q6') or 'fastest answer' in text.casefold()
            category_ceiling = 70
            category_scale = 1.45 if extra_heading else 1.25
            result=fit(text,(w-indent)*.94,h*.94,font_path,category_ceiling,scale=category_scale,category=True)
        elif role=='question' and slot!='R4Q6':
            # December 14 calibration: median manual increase 20.8%;
            # use 15% and a 62pt ceiling to leave a margin for remaining large text.
            result=fit(text,(w-indent)*.91,h*.88,font_path,62,scale=1.15)
            # Dec 30 visual calibration: boost short layouts, trim longer ones.
            if result is not None:
                if len(result[2]) <= 2:
                    trial=fit(text,(w-indent)*.91,h*.88,font_path,75,scale=1.25)
                    if trial is not None and len(trial[2]) <= 2:
                        result=trial
                else:
                    trial=fit(text,(w-indent)*.91,h*.88,font_path,62,scale=1.10)
                    if trial is not None:
                        result=trial
        elif role.startswith('answer'):
            # All rounds may reach 70; retain the calibrated six-answer fit scale.
            answer_ceiling, answer_scale = (80, 1.40) if slot.startswith('R4') else (70, 1.15)
            result=fit(text,(w-indent)*.91,h*.88,font_path,answer_ceiling,scale=answer_scale,avoid_orphan=False)
        else:
            result=fit(text,(w-indent)*.91,h*.88,font_path,70,scale=1.20 if role=='question' else 1.15)
        if result is None:
            warnings.append(f'{slot} {role}: no safe estimated fit >=30; unchanged');continue
        size,orphan,lines=result
        if orphan:warnings.append(f'{slot} {role}: single-word final line may remain')
        if role.startswith('answer') and size<answer_ceiling:warnings.append(f'{slot} {role}: estimated font {size}, below target {answer_ceiling}')
        if old==size and limit==size:continue
        for oid,field,value in [(ident,'TextItem+_fontSizeLimit',limit),(f['_id'],'Size',old)]:
            start,end,t=p.fields[oid,field];fmt='<f' if t==11 else '<d'
            if struct.unpack(fmt,raw[start:end])[0]!=value:raise ValueError('Font field mismatch')
            output[start:end]=struct.pack(fmt,size)
        changes.append((ident,f['_id'],size,slot,role))
    # Reparse BEFORE writing; verify exact changed fields and identical graph.
    after=FontParser(bytes(output));after.run()
    for ident,fid,size,slot,role in changes:
        if after.ob[ident]['TextItem+_fontSizeLimit']!=size or after.ob[fid]['Size']!=size:raise ValueError('Font field verification failed')
        p.ob[ident]['TextItem+_fontSizeLimit']=float(size);p.ob[fid]['Size']=float(size)
    if not same_graph(p.ob,after.ob):raise ValueError('Unexpected changes outside intended font fields')
    if changes:
        dst=Path(path).with_suffix('.font-temp.qx');qx_engine.replace_stream_same_size(path,dst,'slides',bytes(output))
        if qx_engine.extract_stream(dst,'slides')!=bytes(output):raise ValueError('QX font stream verification failed')
        os.replace(dst,path)
    return len(changes),warnings

"""Guarded template revision for the known Elite 6.8 master. No .NET execution."""
from pathlib import Path
import os,struct,shutil,copy,tempfile
from . import sheet_qx_font as t
from .qx_import_tools import qx_engine as e
DEFAULTS={'R3Q2':'Big Screen Scene','R3Q4':'(Fill In Category)','R4Q2':"What's That Song?",'R4Q5':'(Fill In Category)'}
OLD={'R3Q2':'MOVIE CLIP - MANUAL UPDATE','R3Q4':'Actors','R4Q2':"What's That Song",'R4Q5':'State Flags'}

def mapped(raw):
    records={x['start']:x['text'] for x in e.string_records(raw)}
    return all(t.b49.TITLE.match(records.get(n,'')) and f'R{t.b49.TITLE.match(records[n])[1]}Q{t.b49.TITLE.match(records[n])[2]}'==slot for slot,n in e.TITLE_STARTS.items())

def transform(path,labels=None,remove=False):
    raw,p,slides=t.parse(path);g=t.groups(p,slides);edits=[]
    for slot,label in (labels or {}).items():
        q=p.resolve(g[slot][0]['Slide+m_question']);v=q['TextItem+m_text'];text=p.resolve(v);parts=text.split('\r\n')
        if len(parts)<4:raise ValueError('Unexpected media category layout')
        if parts[1]==label:continue
        parts[1]=label;new='\r\n'.join(parts)
        # String records are located from the actual serialized object, not guessed offsets.
        if isinstance(v,tuple):oid=v[1]
        else:
            matches=[i for i in p.string_spans if p.ob[i]==text]
            if len(matches)!=1:raise ValueError('Ambiguous category text record')
            oid=matches[0]
        a,b=p.string_spans[oid];edits.append((a,b,e.payload(new)));p.ob[oid]=new
        # Inline strings are also values of their owning object.
        if not isinstance(v,tuple):q['TextItem+m_text']=new
    removed=False
    if remove:
        slide=g['R4Q6'][1];col=p.resolve(slide['Slide+m_slideItems']);ref=col['_items'];array=p.resolve(ref);active=array[:col['_size']]
        hits=[(i,p.resolve(v)) for i,v in enumerate(active) if isinstance(p.resolve(v),dict) and p.resolve(v).get('_class')=='IQLib.TextShape' and p.resolve(p.resolve(v).get('_text')) in ('First & Last Name','First & Last')]
        if hits:
            if len(hits)!=1 or hits[0][0]!=len(active)-1:raise ValueError('Unexpected Final Wager graphic position; original preserved')
            i,obj=hits[0];start,end=p.array_spans[ref[1]];spans=[(a,b) for a,b,oid in p.ref_spans if start<=a<b<=end and oid==obj['_id']]
            if len(spans)!=1:raise ValueError('Ambiguous Final Wager graphic reference')
            a,b=spans[0];edits.append((a,b,b'\x0a'));array[i]=None
            a,b,kind=p.fields[col['_id'],'_size'];assert kind==8
            col['_size']-=1;edits.append((a,b,struct.pack('<i',col['_size'])))
            removed=True
    if not edits:return removed
    result=bytearray(raw)
    for a,b,new in sorted(edits,reverse=True):result[a:b]=new
    after=t.FontParser(bytes(result));after.run()
    if p.ob!=after.ob:raise ValueError('Unexpected object changes during template revision')
    # Atomic clone, checked after writing. Preserve every other CFB stream.
    path=Path(path);fd,tmp=tempfile.mkstemp(prefix='elite-template-',suffix='.qx',dir=path.parent);os.close(fd);tmp=Path(tmp)
    try:
        shutil.copy2(path,tmp);e.replace_stream_resized_in_place(tmp,'slides',bytes(result))
        if e.extract_stream(tmp,'slides')!=bytes(result):raise ValueError('Template stream readback failed')
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)
    return removed

def normalize_master(path):
    raw,p,slides=t.parse(path)
    if mapped(raw):return
    g=t.groups(p,slides)
    for slot,label in DEFAULTS.items():
        q=p.resolve(g[slot][0]['Slide+m_question']);parts=p.resolve(q['TextItem+m_text']).splitlines()
        if parts[1]!=label:raise ValueError('Not the supported original or revised Elite master template')
    # Restore ONLY the four strings in the temporary upload so the 6.8
    # fixed-offset converter still works. The graphic removal is later than
    # all mapped fields, and is retained. Never alter the user's original.
    transform(path,OLD)
    if not mapped(e.extract_stream(path,'slides')):raise ValueError('Revised template does not match the original converter offsets')

def make_master(src,dst):
    src,dst=Path(src),Path(dst)
    if dst.exists() or src.resolve()==dst.resolve():raise ValueError('Choose a new output filename; original is protected')
    raw,p,slides=t.parse(src)
    if not mapped(raw):raise ValueError('Select the original MASTER UPDATED CONVERTER TEMPLATE.qx')
    shutil.copy2(src,dst)
    try:
        transform(dst,DEFAULTS,True)
        font=t.find_font()
        if font:
            rows=[{'slot':slot,'special':True} for slot in t.b49.SLOTS]
            n,w=t.apply(dst,rows,font,categories_only=True)
            print(f'Category font changes: {n}; review warnings: {len(w)}')
            for message in w:print(message)
        else:print('Days One not detected; master category font sizes preserved. Enable auto-fit during export on Windows.')
        # Verify that this exact revised master can be normalized and exported.
        with tempfile.TemporaryDirectory(dir=dst.parent) as d:
            copy_path=Path(d)/'verify.qx';shutil.copy2(dst,copy_path);normalize_master(copy_path)
    except BaseException:dst.unlink(missing_ok=True);raise
    print('PASS: revised master saved to',dst)
    print('Original protected. Category preview thumbnails may remain cached until QuizXpress refreshes or export regenerates them.')

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('source',type=Path,nargs='?');parser.add_argument('output',type=Path,nargs='?');args=parser.parse_args()
    if args.source is None and args.output is None:
        from tkinter import Tk,filedialog
        root=Tk();root.withdraw()
        source=filedialog.askopenfilename(title='Select original MASTER UPDATED CONVERTER TEMPLATE.qx',filetypes=[('QuizXpress game','*.qx')])
        if not source:root.destroy();raise SystemExit('Cancelled; no changes.')
        output=filedialog.asksaveasfilename(title='Save revised master as a NEW file',initialdir=str(Path(source).parent),initialfile='MASTER ELITE TEMPLATE 56C1.qx',defaultextension='.qx',filetypes=[('QuizXpress game','*.qx')]);root.destroy()
        if not output:raise SystemExit('Cancelled; no changes.')
        make_master(source,output)
    elif args.source and args.output:make_master(args.source,args.output)
    else:parser.error('Supply both source and output, or neither for the file picker.')

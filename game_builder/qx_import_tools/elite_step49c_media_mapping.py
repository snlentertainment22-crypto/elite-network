"""Step 49C: read-only private media and presentation manifest for Elite QX.
Requires Step 49A and 49B scripts beside this file. No publishing or runtime changes.
"""
import argparse, collections, hashlib, json, re, math
from pathlib import Path
from datetime import datetime
import elite_step49a_qx_readonly_extract as a49
import elite_step49b_qx_structured_review as b49

def run(qx,engine_path,out):
    engine=a49.load_engine(engine_path)
    review=b49.extract(qx,engine_path)
    p=b49.Parser(engine.extract_stream(qx,'slides')); root=p.run()
    d,ss,entries,chain=engine.parse_cfb(qx)
    assets={}; streams={}; used=set()
    for e in entries:
        if e[2]!=2 or e[4]<4096: continue
        typ=a49.classify(d[(e[3]+1)*ss:(e[3]+1)*ss+16]); n=e[1]
        if typ:
            if n in assets or not re.fullmatch(r'[0-9a-fA-F]+',n): raise ValueError('Invalid media stream name')
            assets[n]={'file':f'media/{n}.{typ}','type':typ,'size':e[4]}; streams[n]=e
    def val(o,k): return p.resolve(o.get(k))
    def clean(x,depth=0):
        x=p.resolve(x)
        if x is None or isinstance(x,(str,int,float,bool)):return x
        if isinstance(x,bytes):return {'byte_count':len(x),'sha256':hashlib.sha256(x).hexdigest()}
        if depth>=6:return {'unexpanded':True}
        if isinstance(x,list):return [clean(y,depth+1) for y in x]
        if isinstance(x,dict):
            if 'value__' in x:return x['value__']
            return {k:clean(y,depth+1) for k,y in x.items() if k not in ('m_slideStore','SlideItem+m_slide','_fingerPrint')}
        raise ValueError(f'Unexpected object type {type(x)}')
    def proxy(o,key,expected):
        x=val(o,key)
        if x is None:return None
        ids=[val(x,'m_id'),val(x,'m_sharedId')]; matches=[n for n in ids if n in assets]
        if not matches:raise ValueError(f'Unresolved {key}: {ids}')
        n=matches[0]
        if assets[n]['type'] not in expected:raise ValueError(f'Wrong resource type: {key}: {n}')
        used.add(n)
        return {'stream':n,'file':assets[n]['file'],'proxy_id':ids[0],'shared_id':ids[1]}
    def geom(o):return {k:o.get('SlideItem+m_'+k) for k in ('left','top','width','height')}
    def properties(o,skip=()):
        return {k:(None if k=='_measuredLoudness' and isinstance(p.resolve(x),float) and math.isnan(p.resolve(x)) else clean(x)) for k,x in o.items() if k not in skip and k not in ('_id','_class','SlideItem+m_slide') and 'proxy' not in k.lower() and k not in ('_image','_tempDirFile')}
    types={'IQLib.QuestionText','IQLib.Answer','IQLib.Picture','IQLib.Shape','IQLib.TextShape','IQLib.SoundItem','IQLib.VideoItem'}
    col=val(root,'m_slides'); slides=[p.resolve(x) for x in val(col,'_items')[:col['_size']]]
    rolemap={i:(slot['slot'],role) for slot in review['slots'] for role,i in slot['slides'].items()}
    conditional=0; sounds=0; videos=0; backgrounds=0
    for index,(q,row) in enumerate(zip(slides,review['slides']),1):
        if row['object_id']!=q['_id']:raise ValueError('Slide identity mismatch')
        row['slot'],row['role']=rolemap.get(index,(None,'intro_or_rules'))
        row['background']=proxy(q,'Slide+m_bkgndImageProxy',('jpg','png'))
        backgrounds+=bool(row['background'])
        row['slide_rect']=clean(q['Slide+m_rect'])
        row['background_stretch_raw']=clean(q['Slide+_backgroundStretch'])
        row['prize_image']=proxy(q,'Slide+m_prizeImageProxy',('jpg','png'))
        row['slide_flags_raw']={k:clean(x) for k,x in q.items() if k not in ('_id','_class') and (isinstance(p.resolve(x),(str,int,float,bool)) or isinstance(p.resolve(x),dict) and 'value__' in p.resolve(x))}
        items=val(q,'Slide+m_slideItems'); seq=val(items,'_items')[:items['_size']]; mapped=[]
        for z,ref in enumerate(seq):
            o=p.resolve(ref); kind=o['_class']
            if kind not in types:raise ValueError(f'Unsupported item: slide {index}: {kind}')
            entry={'object_id':o['_id'],'class':kind,'z_index':z,'geometry':geom(o),'properties_raw':properties(o),'assets':{}}
            for key in o:
                if 'proxy' not in key.lower() or val(o,key) is None:continue
                expect=('mp3',) if key=='m_binaryProxy' else ('mp4',) if key=='m_videoProxy' else ('jpg','png')
                entry['assets'][key]=proxy(o,key,expect)
            if kind=='IQLib.SoundItem':sounds+=1
            if kind=='IQLib.VideoItem':videos+=1
            if kind in ('IQLib.Shape','IQLib.TextShape'):
                condition=clean(o.get('_condition',o.get('Shape+_condition')))
                entry['condition_raw']=condition
                conditional+=bool(condition)
            mapped.append(entry)
        # Check primary AV object is present in ordered list, not silently lost.
        for k in ('Slide+_sound','Slide+_video'):
            obj=val(q,k)
            if obj is not None and not any(x['object_id']==obj['_id'] for x in mapped):raise ValueError(f'Missing primary AV item slide {index}')
        row['items']=mapped
    if len(slides)!=len(review['slides']):raise ValueError('Slide count mismatch')
    review['source_canvas']=clean(root['m_rcSourceDevice'])
    review['assets']=assets
    review['unreferenced_media']=sorted(set(assets)-used)
    review['status']='PRIVATE REVIEW ONLY — NOT READY TO PUBLISH'
    review['limitations'] += ['Media roles follow explicit slide object references, including shared IDs. Numeric conditional/effect modes and scoring flags are raw; verify runtime interpretation against QuizXpress.','Original audio and video start/end values are preserved in raw units; playback boundaries and sync not yet implemented.','No automatic publication; private notes, filenames and reveal assets must remain protected.','Opening slides may contain legacy rules. Review before adapting for phone play.']
    out.mkdir(parents=True,exist_ok=False); (out/'media').mkdir()
    for n,item in assets.items():
        e=streams[n]; raw=b''.join(d[(x+1)*ss:(x+2)*ss] for x in chain(e[3]))[:e[4]]
        if len(raw)!=e[4]:raise ValueError(f'Truncated asset {n}')
        (out/item['file']).write_bytes(raw);item['sha256']=hashlib.sha256(raw).hexdigest()
    (out/'hosted_media_review.json').write_text(json.dumps(review,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    lines=['PRIVATE REVIEW — NOT READY TO PUBLISH','Source canvas: '+str(review['source_canvas']),f'Assets: {len(assets)}; referenced: {len(used)}; unreferenced: {len(review["unreferenced_media"])}','']
    for row in review['slides']:
        st=row['settings_raw'];lines.append(f'Slide {row["slide"]}: {row["slot"] or "Intro"} / {row["role"]} | timer {st.get("Slide+m_answerTime")} | points {st.get("Slide+m_points")} / {st.get("Slide+m_pointsLow")} | {row["question"]["text"]}')
        if row['background']:lines.append('  Background: '+row['background']['file'])
        for item in row['items']:
            if item['assets']:lines.append(f'  {item["class"]} condition={item.get("condition_raw")} effect={item["properties_raw"].get("m_effect")} | '+', '.join(k+'='+v['file'] for k,v in item['assets'].items()))
        lines.append('')
    (out/'hosted_media_review.txt').write_text('\n'.join(lines),encoding='utf8')
    print(f'PASS: {len(slides)} slides; {backgrounds} backgrounds; {sounds} sound items; {videos} video items; {conditional} conditional overlays')
    print(f'PASS: {len(used)} unique assets referenced by slide objects; {len(assets)} extracted; {len(assets)-len(used)} unreferenced (retained)')
    print('PASS: item order, geometry, font properties and raw timer/scoring/effect settings preserved')
    print(f'Private output: {out}'); print('Original QX, Importer, Builder and production source untouched. No playable game published.')
    return review

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--qx',type=Path);ap.add_argument('--engine',type=Path);ap.add_argument('--out',type=Path);args=ap.parse_args();desktop=Path.home()/'Desktop'
    engine=args.engine or desktop/'Elite Trivia Game Importer 9.13.26'/'Elite Trivia Game Importer 9.13.26'/'Elite_Trivia_Game_Importer_Checkpoint_6_8'/'qx_engine.py'
    if not engine.is_file():raise SystemExit(f'Engine not found: {engine}')
    qx=args.qx
    if qx is None:
        from tkinter import Tk,filedialog
        root=Tk();root.withdraw();name=filedialog.askopenfilename(title='Select completed QX game',filetypes=[('QuizXpress game','*.qx')]);root.destroy()
        if not name:return
        qx=Path(name)
    run(qx,engine,args.out or desktop/('Elite_Step49C_Private_Review_'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')))
if __name__=='__main__':main()

"""Elite Self-Host Step 49A: read-only completed QX discovery/export.
Uses existing Importer 6.8 reader. Private review output, NOT a playable game.
"""
import argparse
import collections
import hashlib
import importlib.util
import json
import re
from datetime import datetime
from pathlib import Path

TITLE = re.compile(r'^Round\s+([1-4])\s+Question\s+([1-6])\s*\r?\n')
SLOTS = [f'R{r}Q{q}' for r in range(1,5) for q in range(1,7)]
PATH_EXT = re.compile(r'\.(mp3|mp4|png|jpe?g|wav|wmv|avi|m4a)$',re.I)

def load_engine(path):
    spec=importlib.util.spec_from_file_location('qx_engine',path)
    if spec is None or spec.loader is None: raise ValueError('Cannot load existing qx_engine.py')
    engine=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    return engine

def classify(header):
    if header.startswith(b'\x89PNG\r\n\x1a\n'): return 'png'
    if header.startswith(b'\xff\xd8\xff'): return 'jpg'
    if header.startswith(b'ID3') or (len(header)>1 and header[0]==255 and header[1]&0xe0==0xe0): return 'mp3'
    if header[4:8]==b'ftyp': return 'mp4'
    return None

def readable(s):
    return len(s.strip())>=12 and all(c.isprintable() or c in '\r\n\t' for c in s) and not PATH_EXT.search(s)

def run(qx, engine_path, out):
    if out.exists(): raise FileExistsError(f'Output already exists: {out}')
    engine=load_engine(engine_path)
    d,ss,entries,chain=engine.parse_cfb(qx)
    streams=[e for e in entries if e[2]==2]
    names=[e[1] for e in streams]
    if len(set(names))!=len(names): raise ValueError('Duplicate stream names; review required')
    def read(e):
        if e[4]<4096: raise ValueError('Mini-stream not supported by current reader')
        raw=b''.join(d[(s+1)*ss:(s+2)*ss] for s in chain(e[3]))[:e[4]]
        if len(raw)!=e[4]: raise ValueError(f'Truncated stream {e[1]}')
        return raw
    slides=read(next(e for e in streams if e[1]=='slides'))
    rec=engine.string_records(slides)
    titles=[(i,TITLE.match(x['text'])) for i,x in enumerate(rec) if TITLE.match(x['text'])]
    if [f'R{m[1]}Q{m[2]}' for i,m in titles]!=SLOTS:
        raise ValueError('Expected 24 ordered category headings; refusing guessed slot mapping')
    end=next((i for i in range(titles[-1][0]+1,len(rec)) if rec[i]['text']=='QuizXpress 2022'),None)
    if end is None: raise ValueError('End of title section not recognized; review required')
    def record(x): return {'offset':x['start'],'text':x['text']}
    inventory=[]
    for e in streams:
        typ=None
        if e[4]>=4096:
            head=d[(e[3]+1)*ss:(e[3]+1)*ss+16]
            typ=classify(head)
        inventory.append({'stream':e[1],'size':e[4],'media_type':typ,'references':[x['start'] for x in rec if x['text']==e[1]]})
    media_names={x['stream'] for x in inventory if x['media_type']}
    slots=[]
    for (i,m),j in zip(titles,[x[0] for x in titles[1:]]+[end]):
        slot=f'R{m[1]}Q{m[2]}'; group=rec[i+1:j]; lines=rec[i]['text'].splitlines()
        texts=[record(x) for x in group if readable(x['text'])]
        expected=3 if slot=='R4Q6' else 2 if slot in ('R1Q6','R2Q6','R3Q6','R3Q2') else 1
        roles={}
        if len(texts)==expected:
            if slot in ('R1Q6','R2Q6','R3Q6'): roles={'hint':texts[0],'question':texts[1]}
            elif slot=='R3Q2': roles={'pre_clip_instruction':texts[0],'question':texts[1]}
            elif slot=='R4Q6': roles={'question':texts[0],'submit_instruction':texts[1],'reveal':texts[2]}
            else: roles={'question':texts[0]}
        slots.append({'slot':slot,'title':record(rec[i]),'category':lines[1] if len(lines)>1 else '', 'title_details':lines[2:], 'candidate_text':texts,'provisional_roles':roles,'original_media_paths':[record(x) for x in group if PATH_EXT.search(x['text'])], 'direct_media_references':[record(x) for x in group if x['text'] in media_names]})
    # A candidate inventory, not a claim that all seven serialized answer labels
    # are enabled or that each group is a scored question.
    groups=[]
    for i,x in enumerate(rec[:-7]):
        if x['text']=='Days One' and x['start']>rec[end]['start']:
            group=rec[i+1:i+8]
            if all(y['text'] and all(c.isprintable() or c in '\r\n\t' for c in y['text']) for y in group):
                groups.append({'offset':x['start'],'labels':[record(y) for y in group]})
    notes=[]
    for i,x in enumerate(rec[:titles[0][0]]):
        if x['text']=='Default Category' and i+1<len(rec):
            notes.append({'offset':x['start'],'candidate_note':record(rec[i+1]),'following_records':[record(y) for y in rec[i+2:i+5]]})
    out.mkdir(parents=True)
    media=out/'media'; media.mkdir()
    byname={e[1]:e for e in streams}
    for item in inventory:
        typ=item['media_type']; n=item['stream']
        if not typ: continue
        if not re.fullmatch(r'[0-9a-fA-F]+',n): raise ValueError(f'Unexpected media stream name {n!r}')
        raw=read(byname[n]); file=media/f'{n}.{typ}'; file.write_bytes(raw)
        item['file']=f'media/{file.name}'; item['sha256']=hashlib.sha256(raw).hexdigest()
    counts=collections.Counter(x['media_type'] for x in inventory if x['media_type'])
    manifest={'status':'PRIVATE REVIEW ONLY — NOT READY TO PUBLISH','source_file':qx.name,'source_bytes':len(d),'source_sha256':hashlib.sha256(d).hexdigest(),'stream_count':len(streams),'media_counts':dict(counts),'slots':slots,'answer_group_candidates':groups,'host_note_candidates':notes,'streams':inventory,'limitations':['Roles are provisional and based on serialized text order.','Active choice count, correct keys, timers, media roles and placement still require structured mapping.','Original host notes may mention legacy keypad/router procedures.','Do not expose these private files to players.']}
    (out/'review.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    (out/'slide_string_records.json').write_text(json.dumps(rec,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['ELITE SELF-HOST — STEP 49A PRIVATE REVIEW','NOT A PLAYABLE GAME',f'Source: {qx.name}',f'Streams: {len(streams)}',f'Media: {dict(counts)}','']
    for x in slots:
        lines.extend([f"{x['slot']} — {x['category']}", *[f"  {k}: {v['text']}" for k,v in x['provisional_roles'].items()], ''])
        if not x['provisional_roles']: lines.append('  UNRESOLVED TEXT ROLES — REVIEW REQUIRED')
    (out/'review.txt').write_text('\n'.join(lines),encoding='utf-8')
    print(f'PASS: {len(slots)}/24 ordered category headings')
    print(f'Provisional text mapping: {sum(bool(x["provisional_roles"]) for x in slots)}/24')
    print(f'Embedded media: {dict(counts)}; {sum(counts.values())} extracted')
    print(f'CFB streams: {len(streams)}; serialized answer groups: {len(groups)}; note candidates: {len(notes)}')
    print(f'Private output: {out}')
    print('Original QX, Importer, Game Builder and production code untouched.')
    return manifest

def main():
    p=argparse.ArgumentParser();p.add_argument('--qx',type=Path);p.add_argument('--engine',type=Path);p.add_argument('--out',type=Path);a=p.parse_args()
    desktop=Path.home()/'Desktop'
    engine=a.engine or desktop/'Elite Trivia Game Importer 9.13.26'/'Elite Trivia Game Importer 9.13.26'/'Elite_Trivia_Game_Importer_Checkpoint_6_8'/'qx_engine.py'
    if not engine.is_file(): raise SystemExit(f'Existing engine not found: {engine}\nRun again with --engine "full path to qx_engine.py"')
    qx=a.qx
    if qx is None:
        from tkinter import Tk,filedialog
        root=Tk();root.withdraw(); name=filedialog.askopenfilename(title='Select completed November 30 QX',filetypes=[('QuizXpress game','*.qx')]);root.destroy()
        if not name: return
        qx=Path(name)
    if not qx.is_file(): raise SystemExit(f'QX not found: {qx}')
    out=a.out or desktop/('Elite_Step49A_Private_Review_'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    run(qx,engine,out)

if __name__=='__main__':main()

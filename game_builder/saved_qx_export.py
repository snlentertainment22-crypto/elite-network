"""Saved revision to approved QX master; no edits to original or master."""
import argparse, copy, hashlib, json, os, shutil, sys, tempfile
from pathlib import Path

MASTER='MASTER ELITE TEMPLATE 56C3.qx'
MASTER_SHA256='ac5a7d188b968456385e8745b1d0ea5aeccaaeff853d03d046d61b0656c06d4a'
SLOTS=[f'R{r}Q{q}' for r in range(1,5) for q in range(1,7)]

def rows_from_draft(draft, clean_rows):
    manifest=draft['manifest']; positions=manifest['slots']
    if [q['slot'] for q in positions]!=SLOTS:
        raise ValueError('Expected the 24 ordered Elite positions')
    slides={s['slide']:s for s in manifest['slides']}
    if len(slides)!=len(manifest['slides']):raise ValueError('Duplicate slide numbers')
    rows=[]; warnings=[]
    for q in positions:
        slot=q['slot']; wager=slot=='R4Q6'; n=6 if slot.startswith('R4') else 4
        row=dict(slot=slot, category=q['category'], question=q['question'],
                 notes=q.get('host_notes') or '', roulette_hint='', answers=['']*6,
                 correct_index=-1, correct='', special=False)
        if wager:
            accepted=q.get('accepted_answers',[])
            if not isinstance(accepted,list) or not accepted or any(not isinstance(a,str) or not a.strip() for a in accepted):
                raise ValueError('Final Wager has no valid saved answer')
            row['correct']=accepted[0]
            if len(accepted)>1:warnings.append('R4Q6: additional accepted answers: '+ '; '.join(accepted[1:]))
            if row['notes']:warnings.append('R4Q6: review original host/factual notes manually; existing master converter owns wager notes.')
        else:
            choices=q['choices']; by_num={a['number']:a['text'] for a in choices}
            if len(choices)!=n or set(by_num)!=set(range(1,n+1)):
                raise ValueError(f'{slot}: unexpected visible answer layout')
            row['answers'][:n]=[by_num[i] for i in range(1,n+1)]
            key=q['correct_letter']
            if not isinstance(key,str) or len(key)!=1 or key not in 'ABCDEF'[:n]:raise ValueError(f'{slot}: invalid correct letter')
            row['correct_index']=ord(key)-65
            row['correct']=row['answers'][row['correct_index']]
            if row['correct']!=q['correct_answer']:raise ValueError(f'{slot}: inconsistent saved correct answer')
            if slot in ('R1Q6','R2Q6','R3Q6'):
                hint=slides[q['slides']['roulette_hint']]
                if hint.get('slot')!=slot or hint.get('role')!='roulette_hint':raise ValueError(f'{slot}: unexpected hint slide')
                row['roulette_hint']=hint['question']['text']
        rows.append(row)
    return clean_rows(rows),warnings

def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def export_master(src, dst, rows):
    import collections, re, struct, math
    from . import saved_qx_mapping as text_test
    from . import saved_qx_growth as growth
    from . import sheet_qx_font as f
    engine=f.qx_engine
    raw=engine.extract_stream(src,'slides'); p=text_test.MappingParser(raw); root=p.run()
    col=p.resolve(root['m_slides']); slides=[p.resolve(x) for x in p.resolve(col['_items'])[:col['_size']]]
    groups=f.groups(p,slides); refs=collections.Counter(x[2] for x in p.ref_spans)
    changes=[]; touched=set(); new_id=max([0]+list(p.ob)+list(p.meta))+1
    def require(ok,msg):
        if not ok:raise ValueError(msg)
    def change(obj,key,value,label,shared_key=False):
        nonlocal new_id
        old=p.resolve(obj[key]); require(isinstance(old,str) and isinstance(value,str),label+': expected text')
        if old==value:return
        start,end,_,_=p.member_spans[obj['_id'],key]
        typ=raw[start]; ident=struct.unpack_from('<i',raw,start+1)[0] if typ in (6,9) else None
        require((obj['_id'],key) not in touched,label+': duplicate edit'); touched.add((obj['_id'],key))
        if typ==6:
            a,b=p.string_spans[ident];require((a,b)==(start+5,end),label+': invalid string span')
            require(refs[ident]==(1 if shared_key else 0),label+': shared direct string; safe export stopped')
            changes.append((a,b,engine.payload(value),label));p.ob[ident]=value;obj[key]=value
        elif typ==9 and not shared_key:
            # Detach only this reference, preserving the original shared string.
            require(end==start+5 and ident in p.ob,label+': invalid reference')
            nid=new_id;new_id+=1
            changes.append((start,end,b'\x06'+struct.pack('<i',nid)+engine.payload(value),label));p.ob[nid]=value;obj[key]=value
        else:raise ValueError(label+': unsupported string record '+str(typ))
    def item(slide):return p.resolve(slide['Slide+m_question'])
    def notes(row):
        value=row['notes']
        if row.get('include_source') is True:
            value=(value+'\r\n\r\n' if value else '')+'Source: '+row['source_url']
        return value
    for row in rows:
        slot=row['slot'];g=groups[slot];wager=slot=='R4Q6'
        require(not row['special'],slot+': unexpected placeholder row')
        require(len(g)==(4 if wager else 3 if slot in ('R1Q6','R2Q6','R3Q6','R3Q2') else 2),slot+': unexpected slide roles')
        cat=item(g[0]); old=p.resolve(cat['TextItem+m_text']);prefix,_,suffix=text_test.category_parts(old,slot)
        require(len(row['category'].splitlines())==1,slot+': category must be a single line')
        change(cat,'TextItem+m_text',prefix+row['category']+suffix,slot+' category')
        if wager:
            change(item(g[1]),'TextItem+m_text',row['question'],slot+' question')
            old=p.resolve(g[2]['_comment'])
            new,n=re.subn(r'ANSWER:\s*[^\r\n]*\s*',lambda m:'ANSWER:   '+row['correct']+' \r\n\r\n',old,count=1)
            require(n==1,slot+': missing master host answer')
            if row.get('include_source') is True:new=new.rstrip()+'\r\n\r\nSource: '+row['source_url']
            change(g[2],'_comment',new,slot+' host answer')
            change(item(g[-1]),'TextItem+m_text',row['question']+'\r\n\r\nAnswer: '+row['correct'],slot+' reveal')
            continue
        s=g[-1];change(item(s),'TextItem+m_text',row['question'],slot+' question')
        host=engine._host_only(p.resolve(s['_comment']));weekly=notes(row)
        note=weekly if weekly.startswith(host) else host+(('\r\n\r\n'+weekly) if weekly else '')
        change(s,'_comment',note,slot+' notes')
        if slot in ('R1Q6','R2Q6','R3Q6'):change(item(g[1]),'TextItem+m_text',row['roulette_hint'],slot+' hint')
        answers={a['m_nAnswer']:a for a in (p.resolve(x) for x in p.resolve(s['Slide+m_answers'])) if a['SlideItem+m_width']>0 and a['SlideItem+m_height']>0}
        n=6 if slot.startswith('R4') else 4
        require(set(answers)==set(range(1,n+1)),slot+': unexpected visible answers')
        for i in range(1,n+1):change(answers[i],'TextItem+m_text',row['answers'][i-1],slot+' answer '+str(i))
        key=chr(65+row['correct_index']);a=p.member_spans[s['_id'],'m_correctAnswer'][0];b=p.member_spans[s['_id'],'Slide+m_correctAnswer'][0]
        require(p.resolve(s['m_correctAnswer'])==p.resolve(s['Slide+m_correctAnswer']),slot+': inconsistent master keys')
        if p.resolve(s['m_correctAnswer'])!=key:
            require(raw[a]==6 and raw[b]==9 and raw[a+1:a+5]==raw[b+1:b+5],slot+': unsupported master key layout')
            change(s,'m_correctAnswer',key,slot+' key',shared_key=True)
        row['_thumb_answers']=row['answers'][:n];row['_thumb_correct_index']=row['correct_index'];row['_thumb_correct_letter']=key
    result=raw;last=len(raw)
    for a,b,new,label in sorted(changes,reverse=True):
        require(0<=a<b<=last,label+': overlapping edits');result=result[:a]+new+result[b:];last=a
    check=f.FontParser(result);check.run()
    require(f.same_graph(p.ob,check.ob),'Unexpected changes outside intended master text fields')
    require(p.trailing_bytes==check.trailing_bytes and (not p.trailing_bytes or raw[-p.trailing_bytes:]==result[-p.trailing_bytes:]),'Unexpected trailing bytes')
    print('PASS: dynamic master object verification;',len(changes),'text fields; logical byte change:',len(result)-len(raw),flush=True)
    before=growth.inventory(src,engine)
    with Path(src).open('rb') as handle:ss=1<<struct.unpack_from('<H',handle.read(32),30)[0]
    if math.ceil(len(result)/ss)>math.ceil(len(raw)/ss):
        data=bytearray(Path(src).read_bytes());stats=growth.grow_regular(data,'slides',result,engine);Path(dst).write_bytes(data);del data
        print('Allocated data/FAT/DIFAT:',stats,flush=True)
    else:
        shutil.copyfile(src,dst);engine.replace_stream_resized_in_place(dst,'slides',result)
    after=growth.inventory(dst,engine);expected=dict(before)
    hits=[k for k,v in before.items() if v[0].casefold()=='slides'];require(len(hits)==1,'Ambiguous slides stream')
    k=hits[0];expected[k]=(before[k][0],len(result),hashlib.sha256(result).hexdigest())
    require(after==expected and engine.extract_stream(dst,'slides')==result,'Stream integrity verification failed')
    print('PASS: all unrelated streams preserved',flush=True)
    # Reuse the established master thumbnail generator only after the graph passes.
    engine._patch_thumbnail_cache(dst,{r['slot']:r for r in rows})
    final=growth.inventory(dst,engine)
    require(final.keys()==after.keys() and all(final[k]==v for k,v in after.items() if v[0].casefold()!='thumbnails'),'Unexpected thumbnail side effects')


MANUAL = ["All weekly songs, movie clips and question/reference pictures must be replaced or checked in QuizXpress; master media remains.", "Custom layouts and individual font overrides are not transferred.", "Review ordinary notes for duplicate template instructions and finish Final Wager factual notes manually.", "Verify gameplay, scoring and keypad Final Wager before hosting."]

def build_saved(source, output, rows, font, selections=(), pictures=None, movie=None):
    from . import sheet_qx_export as e, sheet_qx_font as f, saved_qx_pictures as pic
    rows=e.clean_rows(rows)
    if sha(Path(source))!=MASTER_SHA256:raise ValueError('Use the verified 56C3 master')
    working=copy.deepcopy(rows)
    for row in working:
        if row['special']:
            placeholder=f.qx_engine.SPECIAL_SLOT_PLACEHOLDERS[row['slot']]
            answers=placeholder['answers'];row.update(category=placeholder['category'],question=placeholder['question'],answers=answers+['']*(6-len(answers)),correct_index=0,correct=answers[0],special=False)
    export_master(source,output,working)
    e.verify_export(output,rows,preserve_order=True)
    count,flags=f.apply(output,rows,Path(font)) if font else (0,[])
    e.verify_export(output,rows,preserve_order=True)
    from . import saved_qx_media as media
    done=media.embed(output,selections)
    if movie and any(r['slot']=='R3Q2' and r['special'] for r in rows):raise ValueError('Enable R3Q2 editing before movie export')
    movie_done=media.embed_movie(output,movie)
    selected=pic.embed(output,pictures or {})
    count_pictures,skipped=pic.refresh(output)
    e.verify_export(output,rows,preserve_order=True)
    manual=list(MANUAL)
    manual[0]='Reference pictures embedded: '+str(count_pictures)+'; skipped: '+str(skipped)+'. Matching editor thumbnails generated. Finish media questions and check timer music in QuizXpress.'
    if done:manual.append('Saved timer MP3s embedded: '+', '.join(done)+'. Check playback and clip timing.')
    special_pics=[slot for slot in ('R3Q4','R4Q5') if slot in selected]
    if special_pics:manual.append('Special question pictures embedded: '+', '.join(special_pics)+'. Check effects and layout in Studio; cached special thumbnails may be stale.')
    manual.append('R3Q2 MP4 embedded. Check playback and refresh cached movie preview in Studio if needed.' if movie_done else 'R3Q2 movie clip still requires replacement in Studio.')
    manual.append('Verify remaining master media, including any unselected special question asset.')
    return {'font_changes':count,'font_enabled':bool(font),'warning_count':len(flags),'warnings':flags,'manual':manual,'embedded_mp3_slots':done,'embedded_movie_slot':'R3Q2' if movie_done else None,'embedded_picture_slots':selected,'picture_count':count_pictures,'picture_skips':skipped}

def local_test():
    from . import hosted_review as review, sheet_qx_export as e, sheet_qx_font as f
    ap=argparse.ArgumentParser();ap.add_argument('--master',type=Path,required=True);ap.add_argument('--draft',required=True);ap.add_argument('--output',type=Path,required=True);ap.add_argument('--sample-slot');a=ap.parse_args()
    source=a.master.resolve(strict=True);out=a.output.resolve()
    if source.name.casefold()!=MASTER.casefold() or out.exists() or source==out:raise ValueError('Use approved master and a new output path')
    draft=review.detail(a.draft);rev=draft['saved_state']['revision'];rows,warnings=rows_from_draft(draft,e.clean_rows);font=f.find_font()
    if not font:raise ValueError('Exact Days One font not found')
    print('Testing installed export module:',draft['title'],rev,flush=True)
    before=sha(source)
    with tempfile.TemporaryDirectory(prefix='elite-saved-test-') as d:
        src=Path(d)/'master.qx';dst=Path(d)/'result.qx';shutil.copyfile(source,src)
        from . import saved_qx_media as media
        selections=media.stage(draft,Path(d),review.asset,a.sample_slot)
        if a.sample_slot and a.sample_slot not in [x['slot'] for x in selections]:raise ValueError('Sample slot unavailable')
        from . import saved_qx_pictures as pic
        pictures=pic.stage_saved(draft,Path(d),review.asset)
        summary=build_saved(src,dst,rows,font,selections,pictures)
        if sha(source)!=before or review.detail(a.draft)['saved_state']['revision']!=rev:raise ValueError('Source or saved revision changed')
        with out.open('xb') as target:
            try:
                with dst.open('rb') as stream:shutil.copyfileobj(stream,target)
            except BaseException:
                target.close();out.unlink(missing_ok=True);raise
    print(json.dumps({**summary,'draft_warnings':warnings,'revision':rev},indent=2));print('TEST ONLY:',out)

if __name__=='__main__':local_test()

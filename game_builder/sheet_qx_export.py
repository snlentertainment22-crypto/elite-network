"""Local-only game-sheet review and QX export. No Network inventory changes."""
import json,shutil,tempfile,threading,zipfile,re,copy,struct
from pathlib import Path
from urllib.parse import urlsplit
from http import HTTPStatus
from urllib.parse import quote
from . import hosted_review as review
from . import sheet_qx_reader as reader
from . import sheet_qx_font as typography
from . import sheet_qx_template as template
from .qx_import_tools import qx_engine

LOCK=threading.Lock()
MAX_SHEET=8*1024*1024
MAX_QX=512*1024*1024
MAX_JSON=512*1024
SLOTS=[f'R{r}Q{q}' for r in range(1,5) for q in range(1,7)]

# Reuse the original 6.8 workbook parser; additional strict review checks.
def read_sheet(path):
    with zipfile.ZipFile(path) as z:
        entries=z.infolist()
        if len(entries)>2000 or sum(x.file_size for x in entries)>64*1024*1024:raise ValueError('Workbook is too large when expanded.')
    rows,fmt=reader.SheetReader().read_workbook(path)
    if len(rows)>100:raise ValueError('Expected one 24-position Elite game sheet.')
    return rows,fmt

def source_url(value):
    if not isinstance(value,str) or len(value)>2000 or any(c.isspace() or ord(c)<32 for c in value):
        raise ValueError('Invalid source URL')
    try:
        u=urlsplit(value)
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password:raise ValueError('Invalid source URL')
    except ValueError:raise ValueError('Use a valid HTTP or HTTPS source URL')
    return value


def clean_rows(rows):
    if not isinstance(rows,list) or len(rows)!=24:raise ValueError('Exactly 24 question positions are required.')
    def text(v,n):
        if not isinstance(v,str) or len(v)>n or '\x00' in v:raise ValueError('Invalid or oversized game text.')
        return v.strip()
    out=[]
    for row in rows:
        if not isinstance(row,dict):raise ValueError('Invalid game row.')
        slot=row.get('slot');
        if slot not in SLOTS:raise ValueError('Invalid RD Q slot. Correct the workbook and import again.')
        r=int(slot[1]);q=int(slot[3]);manual=row.get('special') is True;wager=slot=='R4Q6';n=6 if r==4 else 4
        if manual and slot not in reader.MANUAL_CAPABLE_SLOTS:raise ValueError(f'{slot}: cannot be a manual-media placeholder.')
        answers=row.get('answers');idx=row.get('correct_index')
        if not isinstance(answers,list) or len(answers)!=6 or type(idx) is not int:raise ValueError('Invalid answer fields.')
        ans=[text(x,1000) for x in answers]; correct=text(row.get('correct',''),1000) if wager else (ans[idx] if 0<=idx<n else '')
        item={'slot':slot,'round':r,'question_num':q,'category':text(row.get('category',''),500),'question':text(row.get('question',''),3000),'answers':ans,'correct_index':idx,'correct':correct,'notes':text(row.get('notes',''),12000),'roulette_hint':text(row.get('roulette_hint',''),2000),'special':manual,'wager':wager,'mp3_path':''}
        # Keep the source option separate until the writer; repeated cleaning is idempotent.
        if row.get('include_source') is True and not manual:
            item['include_source']=True;item['source_url']=source_url(row.get('source_url',''))
            text(item['notes']+'\n\nSource: '+item['source_url'],12000)
        if not manual:
            if not item['category'] or not item['question'] or not correct:raise ValueError(f'{slot}: category, question and correct answer required.')
            if not wager and (not 0<=idx<n or any(not a for a in ans[:n]) or len({a.casefold() for a in ans[:n]})!=n):raise ValueError(f'{slot}: fill all {n} choices, with no duplicate answers.')
        out.append(item)
    if sorted(x['slot'] for x in out)!=sorted(SLOTS):raise ValueError('Missing or duplicated question positions.')
    return sorted(out,key=lambda x:SLOTS.index(x['slot']))

def verify_export(path,rows,*,preserve_order=False):
    _,p,slides=typography.parse(path);grouped=typography.groups(p,slides)
    def txt(s):return p.resolve(p.resolve(s['Slide+m_question'])['TextItem+m_text'])
    for row in rows:
        slot=row['slot'];group=grouped[slot]
        if row['special']:
            if txt(group[0]).splitlines()[1]!=template.DEFAULTS[slot]:raise ValueError(f'{slot}: media category verification failed.')
            if txt(group[-1])!=qx_engine.SPECIAL_SLOT_PLACEHOLDERS[slot]['question']:raise ValueError(f'{slot}: placeholder verification failed.')
            continue
        if txt(group[0]).splitlines()[1]!=row['category']:raise ValueError(f'{slot}: category verification failed.')
        if slot=='R4Q6':
            if txt(group[1])!=row['question'] or txt(group[-1])!=row['question']+'\r\n\r\nAnswer: '+row['correct']:raise ValueError('Final Wager question or reveal verification failed.')
            # Original QX host-scoring workflow intentionally uses A/B and is
            # NOT the typed-phone Self-Host scoring format.
            comment=p.resolve(group[2]['_comment'])
            if not re.search(r'ANSWER:\s*'+re.escape(row['correct'])+r'\s*(?:\r?\n|$)',comment):raise ValueError('Final Wager host answer verification failed.')
            continue
        s=group[-1]
        if txt(s)!=row['question']:raise ValueError(f'{slot}: question verification failed.')
        a={x['m_nAnswer']:p.resolve(x['TextItem+m_text']) for x in [p.resolve(v) for v in p.resolve(s['Slide+m_answers'])] if x['SlideItem+m_width']>0 and x['SlideItem+m_height']>0}
        key=p.resolve(s['m_correctAnswer'])
        if key!=p.resolve(s['Slide+m_correctAnswer']) or not isinstance(key,str) or len(key)!=1 or key not in 'ABCDEF' or a.get(ord(key)-64)!=row['correct'] or sorted(a.values())!=sorted(row['answers'][:6 if row['round']==4 else 4]):raise ValueError(f'{slot}: answer/key verification failed.')
        if preserve_order:
            n=6 if row['round']==4 else 4
            if set(a)!=set(range(1,n+1)) or [a[i] for i in range(1,n+1)]!=row['answers'][:n] or key!=chr(65+row['correct_index']):
                raise ValueError(f'{slot}: reviewed answer order or correct position changed.')
        if slot in ('R1Q6','R2Q6','R3Q6') and txt(group[1])!=row['roulette_hint']:raise ValueError(f'{slot}: hint verification failed.')
    return len(rows)

def read_exact(h,n,out=None):
    if out is None:
        value=h.rfile.read(n)
        if len(value)!=n:raise ValueError('Incomplete upload.')
        return value
    while n:
        value=h.rfile.read(min(n,1024*1024))
        if not value:raise ValueError('Incomplete upload.')
        out.write(value);n-=len(value)

def respond(h,action):
    def fail(message,status=HTTPStatus.BAD_REQUEST):
        h.close_connection=True
        return h._send_json({'ok':False,'error':message},status)
    if not review.allowed(h) or not review.same_origin(h) or h.headers.get('X-Elite-Sheet-QX')!='1' or h.headers.get('Content-Type')!='application/octet-stream' or h.headers.get('Transfer-Encoding'):
        return fail('Local same-origin Game Builder access required.',HTTPStatus.FORBIDDEN)
    try:length=int(h.headers.get('Content-Length','0'))
    except ValueError:return fail('Invalid upload length.')
    if not 0<length<=(MAX_SHEET if action=='sheet-import' else MAX_QX+MAX_JSON):return fail('Upload exceeds allowed size.')
    if not LOCK.acquire(blocking=False):return fail('Another sheet operation is running.',HTTPStatus.CONFLICT)
    try:
        with tempfile.TemporaryDirectory(prefix='elite-sheet-qx-') as work:
            folder=Path(work)
            if action=='sheet-import':
                path=folder/'game.xlsx'
                with path.open('wb') as f:read_exact(h,length,f)
                rows,fmt=read_sheet(path)
                if review.current() is not None:
                    from .weekly_randomize import shuffle_rows
                    rows=shuffle_rows(rows)
                return h._send_json({'ok':True,'rows':rows,'format':fmt,'font_available':typography.find_font() is not None})
            size=int(h.headers.get('X-Elite-Row-Bytes','0'))
            if not 0<size<=MAX_JSON or not 0<length-size<=MAX_QX:raise ValueError('Invalid reviewed sheet or template size.')
            settings=json.loads(read_exact(h,size).decode('utf-8'))
            rows=clean_rows(settings['rows']); autofit=settings.get('autofit') is True
            font=typography.find_font() if autofit else None
            if autofit and font is None:raise ValueError('Days One font not found in Windows Fonts. Install the same font or uncheck automatic font fitting to retain template sizes.')
            if shutil.disk_usage(folder).free<(length-size)*5+64*1024*1024:raise ValueError('Not enough temporary storage for safe QX export.')
            source=folder/'template.qx'; output=folder/'export.qx'
            with source.open('wb') as f:read_exact(h,length-size,f)
            template.normalize_master(source)
            qx_engine.build_full_game(source,output,copy.deepcopy(rows))
            template.transform(output,remove=True)
            verify_export(output,rows)
            count,warnings=typography.apply(output,rows,font) if font else (0,[])
            verify_export(output,rows)
            summary={'font_changes':count,'font_enabled':autofit,'warnings':warnings[:12],'warning_count':len(warnings),'manual':[x['slot'] for x in rows if x['special']]}
            h.send_response(HTTPStatus.OK);h.send_header('Content-Type','application/octet-stream');h.send_header('Content-Length',str(output.stat().st_size));h.send_header('Cache-Control','no-store');h.send_header('Content-Disposition','attachment; filename="Elite-Game-Converted.qx"');h.send_header('X-Elite-QX-Review',quote(json.dumps(summary,ensure_ascii=True)));h.end_headers()
            with output.open('rb') as f:shutil.copyfileobj(f,h.wfile,1024*1024)
    except (BrokenPipeError,ConnectionResetError):h.close_connection=True
    except (ValueError,KeyError,TypeError,zipfile.BadZipFile,IndexError,struct.error) as exc:
        return fail('Export/import stopped: '+str(exc)[:300])
    except Exception as exc:
        print('Local sheet export failed:',type(exc).__name__,str(exc)[:500]);return fail('Local import/export failed. See server console. Original files unchanged.',HTTPStatus.INTERNAL_SERVER_ERROR)
    finally:LOCK.release()


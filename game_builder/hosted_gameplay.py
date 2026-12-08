"""Step 51A: localhost-only input collection. No scoring or recovery claims."""
import json, time, math, re

INPUTS={'wager','timer','final_wager','final_submit'}
PHASES=INPUTS|{'welcome','category','question','choices','movie_intro','movie','movie_ready','reveal','final_reveal','scores','end'}

def init(c):
    c.execute('''CREATE TABLE IF NOT EXISTS hosted_input_state(event_id TEXT PRIMARY KEY REFERENCES events(id),rev INTEGER NOT NULL,slot INTEGER NOT NULL,phase TEXT NOT NULL,options TEXT NOT NULL,opened REAL NOT NULL,deadline REAL NOT NULL,remaining REAL NOT NULL,paused INTEGER NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS hosted_input_windows(event_id TEXT NOT NULL REFERENCES events(id),slot INTEGER NOT NULL,phase TEXT NOT NULL,PRIMARY KEY(event_id,slot,phase))''')
    c.execute('''CREATE TABLE IF NOT EXISTS hosted_input_eligible(event_id TEXT NOT NULL REFERENCES events(id),slot INTEGER NOT NULL,team_id TEXT NOT NULL REFERENCES teams(id),PRIMARY KEY(event_id,slot,team_id))''')
    c.execute('''CREATE TABLE IF NOT EXISTS hosted_input_records(event_id TEXT NOT NULL REFERENCES events(id),slot INTEGER NOT NULL,phase TEXT NOT NULL,team_id TEXT NOT NULL REFERENCES teams(id),value TEXT NOT NULL,accepted_at REAL NOT NULL,response_ms INTEGER NOT NULL,PRIMARY KEY(event_id,slot,phase,team_id))''')

    c.execute('CREATE TABLE IF NOT EXISTS hosted_scoring_windows(event_id TEXT NOT NULL,slot INTEGER NOT NULL,phase TEXT NOT NULL,duration_ms INTEGER NOT NULL,PRIMARY KEY(event_id,slot,phase))')
    c.execute('CREATE TABLE IF NOT EXISTS hosted_wager_bases(event_id TEXT NOT NULL,slot INTEGER NOT NULL,team_id TEXT NOT NULL,score INTEGER NOT NULL,PRIMARY KEY(event_id,slot,team_id))')
    c.execute('CREATE TABLE IF NOT EXISTS hosted_score_finalized(event_id TEXT NOT NULL,slot INTEGER NOT NULL,PRIMARY KEY(event_id,slot))')
    c.execute('CREATE TABLE IF NOT EXISTS hosted_score_ledger(event_id TEXT NOT NULL,slot INTEGER NOT NULL,team_id TEXT NOT NULL,correct INTEGER NOT NULL,delta INTEGER NOT NULL,score_after INTEGER NOT NULL,bonus INTEGER NOT NULL,PRIMARY KEY(event_id,slot,team_id))')

def slide_for(draft,q,role):
    return next((x for x in draft['manifest']['slides'] if x['slide']==q['slides'].get(role)),None)

def half_up(x): return int(math.floor(float(x)+0.5))
def normalized(x): return ' '.join(re.sub(r'[^a-z0-9]+',' ',str(x or '').strip().casefold()).split())

def finalize(c,e,slot,draft,Rejected):
    if c.execute('SELECT 1 FROM hosted_score_finalized WHERE event_id=? AND slot=?',(e['id'],slot)).fetchone():return
    q=draft['manifest']['slots'][slot]; final=bool(q['slides'].get('typed_submission')); roulette=bool(q['slides'].get('roulette_hint'))
    phase='final_submit' if final else 'timer'
    window=c.execute('SELECT duration_ms FROM hosted_scoring_windows WHERE event_id=? AND slot=? AND phase=?',(e['id'],slot,phase)).fetchone()
    if not window:raise Rejected('Start a fresh event: scoring window not recorded.')
    # Network's linear fastest-answer, half-up and wager formulas, adapted to imported QX values.
    if not (final or roulette):
        settings=slide_for(draft,q,'question')['settings_raw']; hi=int(settings['Slide+m_points']); lo=int(settings['Slide+m_pointsLow']); bonuses=[int(settings.get('Slide+_bonus'+str(i),0)) for i in (1,2,3)]
        if not 0<=lo<=hi or any(v<0 for v in bonuses) or any(int(settings.get(k,0)) for k in ('Slide+m_pointsToLoose','Slide+m_pointsToLooseLow','Slide+m_pointsToLooseOnNoAnswer')):raise Rejected('Unsupported imported scoring settings. Review game before continuing.')
        bonuses=[v for v in bonuses if v>0]
    else: hi=lo=0;bonuses=[]
    teams=c.execute('SELECT t.* FROM teams t JOIN hosted_input_eligible x ON t.id=x.team_id WHERE x.event_id=? AND x.slot=? ORDER BY t.number',(e['id'],slot)).fetchall()
    records={r['team_id']:r for r in c.execute('SELECT * FROM hosted_input_records WHERE event_id=? AND slot=? AND phase=?',(e['id'],slot,phase))}
    winners=sorted((r for r in records.values() if not final and r['value']==q['correct_letter']),key=lambda r:(r['response_ms'],r['accepted_at'],r['team_id']))
    bonus_by={r['team_id']:b for r,b in zip(winners,bonuses)}
    for t in teams:
        r=records.get(t['id']); score=t['score']; bonus=0;delta=0
        correct=bool(r and (normalized(r['value']) in {normalized(a) for a in q['accepted_answers'] if normalized(a)} if final else r['value']==q['correct_letter']))
        base=c.execute('SELECT score FROM hosted_wager_bases WHERE event_id=? AND slot=? AND team_id=?',(e['id'],slot,t['id'])).fetchone()
        if final:
            w=record(c,e,{'slot':slot},t,'final_wager'); amount=base['score'] if w and w['value']=='ALL IN' and base else 0;delta=amount if correct else -amount
        elif roulette:
            w=record(c,e,{'slot':slot},t,'wager'); amount=half_up(base['score']*int(w['value'])/100) if w and base else 0;delta=amount if correct else -amount
        elif correct:
            progress=min(1,max(0,r['response_ms']/max(1,window['duration_ms'])));bonus=bonus_by.get(t['id'],0);delta=half_up(hi-(hi-lo)*progress)+bonus
        new=max(0,score+delta)
        c.execute('UPDATE teams SET score=? WHERE id=?',(new,t['id']))
        c.execute('INSERT INTO hosted_score_ledger VALUES(?,?,?,?,?,?,?)',(e['id'],slot,t['id'],int(correct),new-score,new,bonus))
    c.execute('INSERT INTO hosted_score_finalized VALUES(?,?)',(e['id'],slot))

def ranked(c,e):
    return c.execute("SELECT t.*,COALESCE((SELECT SUM(r.response_ms) FROM hosted_score_ledger l JOIN hosted_input_records r ON r.event_id=l.event_id AND r.slot=l.slot AND r.team_id=l.team_id AND r.phase IN ('timer','final_submit') WHERE l.event_id=t.event_id AND l.team_id=t.id AND l.correct=1),0) AS correct_response_ms FROM teams t WHERE t.event_id=? ORDER BY t.score DESC,correct_response_ms,t.number",(e['id'],)).fetchall()

def current(c,e):
    return c.execute('SELECT * FROM hosted_input_state WHERE event_id=?',(e['id'],)).fetchone()

def eligible(c,e,s):
    if s['phase'] not in INPUTS:return []
    rows=c.execute('SELECT t.* FROM teams t JOIN hosted_input_eligible x ON x.team_id=t.id WHERE x.event_id=? AND x.slot=? ORDER BY t.number',(e['id'],s['slot'])).fetchall()
    if s['phase']=='final_submit':
        rows=[t for t in rows if (r:=record(c,e,s,t,'final_wager')) and r['value']=='ALL IN']
    return rows

def record(c,e,s,t,phase=None):
    return c.execute('SELECT * FROM hosted_input_records WHERE event_id=? AND slot=? AND phase=? AND team_id=?',(e['id'],s['slot'],phase or s['phase'],t['id'])).fetchone()

def info(c,e,t=None,draft=None):
    s=current(c,e)
    if not s:return {'rev':0,'phase':'waiting','slot':None,'seconds':0,'paused':False}
    now=time.time(); teams=eligible(c,e,s)
    result={'rev':s['rev'],'phase':s['phase'],'slot':s['slot'],'seconds':max(0,math.ceil(s['remaining'] if s['paused'] else s['deadline']-now)) if s['phase'] in INPUTS else 0,'paused':bool(s['paused']), 'remaining_ms':max(0,round(1000*(s['remaining'] if s['paused'] else s['deadline']-now)))}
    if t is None:
        result['pending_team_numbers']=[x['number'] for x in teams if not record(c,e,s,x)]
        result['eligible_count']=len(teams)
    else:
        r=record(c,e,s,t) if s['phase'] in INPUTS else None
        result.update(options=json.loads(s['options']) if s['phase'] in INPUTS else [],eligible=any(x['id']==t['id'] for x in teams),submitted=r['value'] if r else None,accepting=s['phase'] in INPUTS and not s['paused'] and now<s['deadline'])
        if draft is not None and s['slot']<24:
            q=draft['manifest']['slots'][s['slot']];phase=s['phase']
            result['prompt']='';result['progress']=q.get('slot','')
            if phase=='wager':
                h=slide_for(draft,q,'roulette_hint');result['prompt']=h['question']['text'] if h else ''
            elif phase in ('timer','final_wager','final_submit','reveal','final_reveal'):
                result['prompt']=re.sub(r'Write your answer on your final slip\.','',q.get('question',''),flags=re.I).strip()
                if phase=='timer':
                    texts={chr(64+x['number']):x['text'] for x in q['choices']}
                    result['options']=[{**o,'label':texts[o['value']]} for o in result['options']]
            if phase in ('reveal','final_reveal','scores'):
                rr=c.execute('SELECT correct,delta,score_after,bonus FROM hosted_score_ledger WHERE event_id=? AND slot=? AND team_id=?',(e['id'],s['slot'],t['id'])).fetchone()
                if rr:result['result']=dict(rr)
                if phase in ('reveal','final_reveal') and c.execute('SELECT 1 FROM hosted_score_finalized WHERE event_id=? AND slot=?',(e['id'],s['slot'])).fetchone():result['answer_display']=q['accepted_answers'][0] if phase=='final_reveal' else q['correct_answer']
                if phase=='scores':
                    result['rank']=next(i for i,x in enumerate(ranked(c,e),1) if x['id']==t['id'])
                    result['team_count']=c.execute('SELECT count(*) FROM teams WHERE event_id=?',(e['id'],)).fetchone()[0]
    return result

def transition(c,e,p,draft,Rejected):
    s=current(c,e); rev=s['rev'] if s else 0
    if type(p.get('rev')) is not int or p['rev']!=rev:raise Rejected('Host state changed. End the local test before restarting.')
    phase=p.get('phase'); slot=p.get('slot'); ms=p.get('ms'); paused=p.get('paused')
    if phase not in PHASES or type(slot) is not int or not 0<=slot<=24 or type(ms) is not int or not 0<=ms<=3600000 or type(paused) is not bool:raise Rejected('Invalid phase request.')
    if slot==24 and phase!='end':raise Rejected('Invalid final position.')
    same=bool(s and s['slot']==slot and s['phase']==phase)
    now=time.time(); options=[]; opened=now; left=ms/1000
    if same:
        if s['phase'] in INPUTS:
            if paused==bool(s['paused']):raise Rejected('Input window already open or closed.')
            left=max(0,s['remaining'] if s['paused'] else s['deadline']-now)
        options=json.loads(s['options']); opened=s['opened']
        if s['phase'] in INPUTS and s['paused'] and not paused:opened+=max(0,now-(s['deadline']-s['remaining']))
    elif phase in INPUTS:
        if c.execute('SELECT 1 FROM hosted_score_finalized WHERE event_id=? AND slot=?',(e['id'],slot)).fetchone():raise Rejected('Question already scored.')
        if paused or not 1<=ms<=600000:raise Rejected('Invalid input duration.')
        q=draft['manifest']['slots'][slot]; slides=q['slides']
        if phase=='timer':
            if slides.get('typed_submission'):raise Rejected('Typed final requires final submit.')
            if slides.get('roulette_hint') and not c.execute("SELECT 1 FROM hosted_input_windows WHERE event_id=? AND slot=? AND phase='wager'",(e['id'],slot)).fetchone():raise Rejected('Roulette must open wagering first.')
            for x in q['choices']:
                n=x['number']; text=x['text'].strip()
                if type(n) is not int or not 1<=n<=6:raise Rejected('Unsupported choice number.')
                label=chr(64+n)
                options.append({'value':label,'label':text if len(q['choices'])==2 and text.casefold() in ('true','false') else label})
            if len(options) not in (2,4,6) or len({x['value'] for x in options})!=len(options):raise Rejected('Unsupported answer choices.')
        elif phase=='wager':
            if not slides.get('roulette_hint'):raise Rejected('Not a Roulette question.')
            options=[{'value':x,'label':x+'%'} for x in ('0','50','100')]
        else:
            if not slides.get('typed_submission'):raise Rejected('Not a final wager question.')
            if phase=='final_wager':options=[{'value':'ALL IN','label':'ALL IN'},{'value':'SAVE MY POINTS','label':'SAVE MY POINTS'}]
            elif not c.execute("SELECT 1 FROM hosted_input_windows WHERE event_id=? AND slot=? AND phase='final_wager'",(e['id'],slot)).fetchone():raise Rejected('Final decision must open first.')
        if c.execute('SELECT 1 FROM hosted_input_windows WHERE event_id=? AND slot=? AND phase=?',(e['id'],slot,phase)).fetchone():raise Rejected('This input window was already used. End test and start a new event to replay.')
        c.execute('INSERT INTO hosted_input_windows VALUES(?,?,?)',(e['id'],slot,phase))
        c.execute('INSERT INTO hosted_scoring_windows VALUES(?,?,?,?)',(e['id'],slot,phase,ms))
        if phase in ('wager','final_wager') or (phase=='timer' and not slides.get('roulette_hint')):
            c.execute('INSERT OR IGNORE INTO hosted_input_eligible SELECT event_id,?,id FROM teams WHERE event_id=?',(slot,e['id']))
    if not same and paused:raise Rejected('Cannot open a paused phase.')
    if not same and phase in ('reveal','final_reveal'):
        expected='timer' if phase=='reveal' else 'final_submit'
        if not s or s['slot']!=slot or s['phase']!=expected:raise Rejected('Reveal requires the active answer window.')
        finalize(c,e,slot,draft,Rejected)
    if phase=='scores' and not c.execute('SELECT 1 FROM hosted_score_finalized WHERE event_id=? AND slot=?',(e['id'],slot)).fetchone():raise Rejected('Question is not scored.')
    # Never accept responses after expiry; response_ms excludes acknowledged pauses.
    c.execute('INSERT OR REPLACE INTO hosted_input_state VALUES(?,?,?,?,?,?,?,?,?)',(e['id'],rev+1,slot,phase,json.dumps(options),opened,now+left,left,int(paused)))
    return info(c,e)

def submit(c,e,t,p,Rejected):
    s=current(c,e)
    if not s or s['phase'] not in INPUTS or type(p.get('slot')) is not int or p['slot']!=s['slot'] or p.get('phase')!=s['phase']:raise Rejected('That answer window is closed.')
    old=record(c,e,s,t)
    if old:
        if p.get('value')==old['value']:return info(c,e,t)
        raise Rejected('Your submission is already locked.')
    now=time.time()
    if s['paused'] or now>=s['deadline']:raise Rejected('Submissions are paused or closed.')
    if not any(x['id']==t['id'] for x in eligible(c,e,s)):raise Rejected('Your team is not eligible for this window.')
    v=p.get('value')
    if not isinstance(v,str):raise Rejected('Invalid response.')
    if s['phase']=='final_submit':
        v=v.strip()
        if not v or len(v)>160 or any(ord(x)<32 for x in v):raise Rejected('Enter an answer of 1–160 characters.')
    elif v not in [x['value'] for x in json.loads(s['options'])]:raise Rejected('Invalid response option.')
    if s['phase'] in ('wager','final_wager'):
        c.execute('INSERT INTO hosted_wager_bases VALUES(?,?,?,?)',(e['id'],s['slot'],t['id'],t['score']))
    c.execute('INSERT INTO hosted_input_records VALUES(?,?,?,?,?,?,?)',(e['id'],s['slot'],s['phase'],t['id'],v,now,max(0,round((now-s['opened'])*1000))))
    return info(c,e,t)


def analyzer(c,e):
    """Host-only view of existing event records; no scoring or state mutation."""
    s=current(c,e)
    if not s or s['phase'] in ('welcome','end') or not 0<=s['slot']<24:
        return None
    slot=s['slot']; phase=s['phase']
    teams=c.execute('SELECT id,number,name,score FROM teams WHERE event_id=? ORDER BY number',(e['id'],)).fetchall()
    eligible_ids={r['team_id'] for r in c.execute('SELECT team_id FROM hosted_input_eligible WHERE event_id=? AND slot=?',(e['id'],slot))}
    active_ids={r['id'] for r in eligible(c,e,s)}
    records={(r['team_id'],r['phase']):r for r in c.execute('SELECT * FROM hosted_input_records WHERE event_id=? AND slot=?',(e['id'],slot))}
    finalized=bool(c.execute('SELECT 1 FROM hosted_score_finalized WHERE event_id=? AND slot=?',(e['id'],slot)).fetchone())
    ledger={r['team_id']:r for r in c.execute('SELECT * FROM hosted_score_ledger WHERE event_id=? AND slot=?',(e['id'],slot))} if finalized else {}
    accepting=phase in INPUTS and not s['paused'] and time.time()<s['deadline']
    rows=[]
    for t in teams:
        ident=t['id']; w=records.get((ident,'wager')) or records.get((ident,'final_wager'))
        a=records.get((ident,'timer')) or records.get((ident,'final_submit'))
        r=records.get((ident,phase)); l=ledger.get(ident)
        if phase in INPUTS:
            status='LOCKED' if r else 'NOT ELIGIBLE' if ident not in active_ids else 'PAUSED' if s['paused'] else 'PENDING' if accepting else 'NO RESPONSE'
        elif finalized: status='SCORED' if l else 'NOT ELIGIBLE'
        else: status='WAITING'
        rows.append({'number':t['number'],'name':t['name'],'score':t['score'],'status':status,
                     'wager':w['value']+('%' if w['phase']=='wager' else '') if w else None,
                     'answer':a['value'] if a else None,'response_ms':a['response_ms'] if a else None,
                     'eligible':ident in eligible_ids,'correct':bool(l['correct']) if l else None,
                     'delta':l['delta'] if l else None,'bonus':l['bonus'] if l else None})
    return {'slot':slot,'phase':phase,'rev':s['rev'],'finalized':finalized,'accepting':accepting,
            'eligible_count':len(active_ids),'received_count':sum((i,phase) in records for i in active_ids), 'rows':rows}


def analyzer_completed_slots(c,e):
    """Only finalized positions in this event are selectable."""
    return [r['slot'] for r in c.execute('SELECT slot FROM hosted_score_finalized WHERE event_id=? AND slot>=0 AND slot<24 ORDER BY slot',(e['id'],))]


def analyzer_history(c,e,slot,draft=None):
    """Read an immutable question ledger, not the current roster's total scores."""
    if type(slot) is not int or not 0<=slot<24 or slot not in analyzer_completed_slots(c,e):
        return None
    q=draft['manifest']['slots'][slot] if draft else {}
    choices={chr(64+x['number']):x['text'] for x in q.get('choices',[]) if type(x.get('number')) is int and 1<=x['number']<=6}
    final=bool(q.get('slides',{}).get('typed_submission'))
    correct_answer=(q.get('accepted_answers') or [''])[0] if final else q.get('correct_answer','')
    records={(r['team_id'],r['phase']):r for r in c.execute('SELECT * FROM hosted_input_records WHERE event_id=? AND slot=?',(e['id'],slot))}
    ledger=c.execute('''SELECT l.*,t.number,t.name FROM hosted_score_ledger l JOIN teams t ON t.id=l.team_id AND t.event_id=l.event_id WHERE l.event_id=? AND l.slot=? ORDER BY t.number''',(e['id'],slot)).fetchall()
    rows=[]
    for l in ledger:
        ident=l['team_id'];w=records.get((ident,'wager')) or records.get((ident,'final_wager'))
        a=records.get((ident,'timer')) or records.get((ident,'final_submit'))
        answer=a['value'] if a else None
        if a and a['phase']=='timer' and answer in choices:answer=answer+' — '+choices[answer]
        status='SCORED' if a else 'SAVED POINTS' if w and w['phase']=='final_wager' and w['value']=='SAVE MY POINTS' else 'NO RESPONSE'
        rows.append({'number':l['number'],'name':l['name'],'score':l['score_after'],'status':status,
                     'wager':w['value']+('%' if w['phase']=='wager' else '') if w else None,
                     'answer':answer,'response_ms':a['response_ms'] if a else None,
                     'eligible':True,'correct':bool(l['correct']) if a else None,'delta':l['delta'],'bonus':l['bonus']})
    return {'slot':slot,'phase':'history','finalized':True,'rows':rows,'question':q.get('question',''),
            'correct_answer':correct_answer,'category':q.get('category','')}

"""Step 49B: private read-only QX object graph review. No .NET deserialization or execution.
Uses existing trusted local qx_engine.py for CFB extraction. Supports observed NRBF records only.
"""
import struct,collections
class Parser:
 def __init__(self,b): self.b=b;self.p=0;self.ob={};self.meta={};self.lib={};self.count=collections.Counter();self.stack=[]
 def take(self,n):
  if n<0 or self.p+n>len(self.b):raise ValueError(('length',self.p,n))
  x=self.b[self.p:self.p+n];self.p+=n;return x
 def u8(self):return self.take(1)[0]
 def i32(self):return struct.unpack('<i',self.take(4))[0]
 def str(self):
  n=0
  for i in range(5):
   v=self.u8();n|=(v&127)<<(7*i)
   if v<128:return self.take(n).decode('utf-8')
  raise ValueError('bad string')
 def prim(self,t):
  fmt={1:'?',2:'B',6:'d',7:'h',8:'i',9:'q',10:'b',11:'f',12:'q',13:'Q',14:'H',15:'I',16:'Q'}
  if t==3:
   c=self.u8();n=0 if c<128 else 1 if c<224 else 2 if c<240 else 3;return (bytes([c])+self.take(n)).decode('utf8')
  if t==5:return self.str()
  if t==18:return self.str()
  f=fmt[t];return struct.unpack('<'+f,self.take(struct.calcsize(f)))[0]
 def extra(self,t):
  if t in (0,7):return self.u8()
  if t==3:return self.str()
  if t==4:return (self.str(),self.i32())
  return None
 def obj(self,oid,name,names,types):
  obj={'_id':oid,'_class':name};self.ob[oid]=obj
  for n,(t,x) in zip(names,types):
   self.stack.append((name,n,self.p))
   obj[n]=self.prim(x) if t==0 else self.rec()
   self.stack.pop()
  return obj
 def arr(self,oid,n,t,x):
  if n<0 or n>2000000:raise ValueError(('array',n))
  a=[];self.ob[oid]=a
  if t==0 and x==2: self.ob[oid]=self.take(n);return self.ob[oid]
  while len(a)<n:
   v=self.prim(x) if t==0 else self.rec()
   if isinstance(v,tuple) and v[0]=='nulls':a.extend([None]*v[1])
   else:a.append(v)
  if len(a)!=n:raise ValueError('array overrun')
  return a
 def rec(self):
  start=self.p;t=self.u8();self.count[t]+=1
  if t==0:return ('header',self.i32(),self.i32(),self.i32(),self.i32())
  if t==1:
   oid=self.i32();m=self.i32();return self.obj(oid,*self.meta[m])
  if t in (2,3,4,5):
   oid=self.i32();name=self.str();n=self.i32()
   if not 0<=n<=512:raise ValueError("invalid member count")
   names=[self.str() for _ in range(n)]
   if t in (4,5):
    ts=[self.u8() for _ in names];types=[(v,self.extra(v)) for v in ts]
   else:types=[(2,None)]*n
   if t in (3,5):self.i32()
   self.meta[oid]=(name,names,types);return self.obj(oid,name,names,types)
  if t==6:
   oid=self.i32();v=self.str();self.ob[oid]=v;return v
  if t==7:
   oid=self.i32();kind=self.u8();rank=self.i32()
   if not 1<=rank<=16:raise ValueError("invalid array rank")
   dims=[self.i32() for _ in range(rank)];
   if any(d<0 for d in dims):raise ValueError("invalid array dimensions")
   if kind>=3:[self.i32() for _ in dims]
   typ=self.u8();x=self.extra(typ);n=1
   for d in dims:n*=d
   return self.arr(oid,n,typ,x)
  if t==8:return self.prim(self.u8())
  if t==9:return ('ref',self.i32())
  if t==10:return None
  if t==11:return ('end',)
  if t==12:
   i=self.i32();self.lib[i]=self.str();return self.rec()
  if t in (13,14):return ('nulls',self.u8() if t==13 else self.i32())
  if t in (15,16,17):
   oid=self.i32();n=self.i32();return self.arr(oid,n,0 if t==15 else 2,self.u8() if t==15 else None)
  raise ValueError(('unknown',start,t))
 def run(self):
  h=self.rec()
  if not isinstance(h,tuple) or h[0]!="header" or h[3:]!=(1,0):raise ValueError("invalid NRBF header")
  self.root=h[1]
  while self.p<len(self.b):
   v=self.rec()
   if v==('end',):
    self.trailing_bytes=len(self.b)-self.p  # ignore data after NRBF MessageEnd; QX stream can retain padding
    return self.ob[self.root]
  raise ValueError("missing message end")
 def resolve(self,v):return self.ob[v[1]] if isinstance(v,tuple) and v[0]=='ref' else v

import argparse, hashlib, importlib.util, json, re
from pathlib import Path
from datetime import datetime
TITLE=re.compile(r'^Round\s+([1-4])\s+Question\s+([1-6])\s*\r?\n')
SLOTS=[f'R{r}Q{q}' for r in range(1,5) for q in range(1,7)]

def require(ok,message):
 if not ok: raise ValueError(message)

def extract(qx,engine):
 spec=importlib.util.spec_from_file_location('qx_engine',engine)
 m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
 data=m.extract_stream(qx,'slides')
 require(len(data)<=16*1024*1024,'Unexpected slide stream size')
 p=Parser(data);root=p.run();require(root['_class']=='IQLib.SlideStore','Unexpected root')
 def val(o,k): return p.resolve(o[k])
 def scalar(v):
  v=p.resolve(v)
  if isinstance(v,dict) and 'value__' in v:return v['value__']
  return v
 def geometry(o):return {k:o['SlideItem+m_'+k] for k in ('left','top','width','height')}
 def text_item(o):
  return {'text':val(o,'TextItem+m_text'),'geometry':geometry(o),'font_size_limit':o.get('TextItem+_fontSizeLimit')}
 sl=val(root,'m_slides'); items=val(sl,'_items'); n=sl['_size'];require(0<n<=len(items)<=1000,'Invalid slide count')
 result=[]
 for i,ref in enumerate(items[:n]):
  q=p.resolve(ref);require(q['_class']=='IQLib.Question',f'Unsupported slide class at {i+1}')
  question=text_item(val(q,'Slide+m_question')); answers=[]
  for a in val(q,'Slide+m_answers'):
   a=p.resolve(a); r=text_item(a); r['number']=a['m_nAnswer']; r['active_geometry']=r['geometry']['width']>0 and r['geometry']['height']>0; r['wager_percentage_raw']=a['_wagerPercentage']; answers.append(r)
  require(len({a['number'] for a in answers})==len(answers),'Duplicate choice number')
  key=val(q,'m_correctAnswer');require(key==val(q,'Slide+m_correctAnswer'),f'Conflicting stored answer keys on slide {i+1}')
  fields=['Slide+m_answerTime','Slide+m_points','Slide+m_pointsLow','Slide+m_pointsToLoose','Slide+m_pointsToLooseLow','Slide+m_pointsToLooseOnNoAnswer','Slide+_bonus1','Slide+_bonus2','Slide+_bonus3','_timerMode','_countdownMode','_shuffleMode','_delayBeforeAnswer','_delayBeforeAnswersManual','_delayBetweenAnswers','_syncDelayBeforeAnswerWithMedia','_inputType','_textEvaluationMode','_textEvaluationTolerance','inPlaceWager','Slide+_wagerType','Slide+m_slideType','Slide+m_questionType','_showAnswersAction','_correctAnswersMode']
  settings={k:scalar(q[k]) for k in fields if k in q}
  result.append({'slide':i+1,'object_id':q['_id'],'question':question,'host_notes':val(q,'_comment'),'stored_key':key,'answers':answers,'settings_raw':settings})
 titles=[(i,TITLE.match(s['question']['text'])) for i,s in enumerate(result) if TITLE.match(s['question']['text'])]
 require([f'R{m[1]}Q{m[2]}' for i,m in titles]==SLOTS,'Unexpected ordered categories; no guessed mapping')
 slots=[]
 for (i,m),j in zip(titles,[a[0] for a in titles[1:]]+[len(result)]):
  slot=f'R{m[1]}Q{m[2]}'; slides=result[i:j]; expected=4 if slot=='R4Q6' else 3 if slot in ('R1Q6','R2Q6','R3Q6','R3Q2') else 2
  require(len(slides)==expected,f'Unexpected slide sequence {slot}')
  roles=['category','wager_question','typed_submission','reveal'] if slot=='R4Q6' else ['category','roulette_hint','question'] if slot in ('R1Q6','R2Q6','R3Q6') else ['category','movie_instruction','question'] if slot=='R3Q2' else ['category','question']
  rolemap=dict(zip(roles,slides)); lines=slides[0]['question']['text'].splitlines(); row={'slot':slot,'category':lines[1],'category_text':slides[0]['question']['text'],'slides':{k:v['slide'] for k,v in rolemap.items()}}
  if slot=='R4Q6':
   sub=rolemap['typed_submission']; raw=sub['stored_key']
   if raw=='A' and sub['question']['text'].strip().startswith('Host is now entering answers'):
    notes=re.findall(r'(?im)^ANSWER:[ \t]*(.+?)[ \t]*\r?$',sub['host_notes'] or '')
    reveal=re.findall(r'(?im)^Answer:[ \t]*(.+?)[ \t]*\r?$',rolemap['reveal']['question']['text'])
    require(len(notes)==len(reveal)==1 and notes[0].strip().casefold()==reveal[0].strip().casefold(),'Conflicting legacy final answer')
    raw=notes[0].strip()
   require(isinstance(raw,str) and raw.strip() and not re.fullmatch('[A-G]',raw),'Missing typed answer')
   row.update(question=rolemap['wager_question']['question']['text'],accepted_answers=[v.strip() for v in raw.split(';') if v.strip()],reveal=rolemap['reveal']['question']['text'],wager_choices=[a['text'] for a in rolemap['wager_question']['answers'] if a['active_geometry']],host_notes=sub['host_notes'])
  else:
   q=rolemap['question']; active=[a for a in q['answers'] if a['active_geometry']];key=q['stored_key'];require(isinstance(key,str) and re.fullmatch('[A-G]',key),f'Unexpected correct answer key at {slot}')
   correct=[a['text'] for a in active if a['number']==ord(key)-64];require(len(correct)==1,f'Correct answer not among visible choices at {slot}');require(len(active)>=2,f'Too few choices at {slot}')
   row.update(question=q['question']['text'],choices=active,correct_letter=key,correct_answer=correct[0],host_notes=q['host_notes'],inactive_choices=[a for a in q['answers'] if not a['active_geometry']])
  slots.append(row)
 return {'status':'PRIVATE REVIEW ONLY — NOT READY TO PUBLISH','source_file':qx.name,'source_sha256':hashlib.file_digest(qx.open('rb'),'sha256').hexdigest(),'slide_count':n,'slots':slots,'slides':result,'limitations':['Active choices inferred from nonzero stored dimensions, not verified in live QuizXpress.','Raw timer and scoring fields are preserved, not interpreted as final runtime rules.','Slide sequences use existing Elite template structure; unsupported variants fail closed.','Media, typography fidelity and gameplay are not yet implemented.']}

def main():
 a=argparse.ArgumentParser();a.add_argument('--qx',type=Path);a.add_argument('--engine',type=Path);a.add_argument('--out',type=Path);a=a.parse_args();desktop=Path.home()/'Desktop'
 engine=a.engine or desktop/'Elite Trivia Game Importer 9.13.26'/'Elite Trivia Game Importer 9.13.26'/'Elite_Trivia_Game_Importer_Checkpoint_6_8'/'qx_engine.py'
 if not engine.is_file():raise SystemExit(f'Engine not found: {engine}')
 qx=a.qx
 if qx is None:
  from tkinter import Tk,filedialog
  root=Tk();root.withdraw();name=filedialog.askopenfilename(title='Select completed QX game',filetypes=[('QuizXpress game','*.qx')]);root.destroy()
  if not name:return
  qx=Path(name)
 data=extract(qx,engine)
 out=a.out or desktop/('Elite_Step49B_Private_Review_'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'));out.mkdir(parents=True,exist_ok=False)
 (out/'structured_review.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
 lines=['PRIVATE REVIEW — NOT READY TO PUBLISH','']
 for s in data['slots']:
  lines.extend([f"{s['slot']} — {s['category']}",s['question']])
  if 'choices' in s:
   lines.extend([f"{chr(64+x['number'])}. {x['text']}" for x in s['choices']]);lines.append(f"Stored correct: {s['correct_letter']} — {s['correct_answer']}")
  else:lines.append('Accepted typed answers: '+ ' | '.join(s['accepted_answers']))
  lines.append('')
 (out/'structured_review.txt').write_text('\n'.join(lines),encoding='utf8')
 print(f"PASS: {data['slide_count']} serialized slides resolved directly")
 print(f"PASS: {len(data['slots'])}/24 ordered slots; {sum('choices' in s for s in data['slots'])}/23 multiple-choice keys; 1 typed final")
 print('Choice counts: '+', '.join(s['slot']+'='+str(len(s['choices'])) for s in data['slots'] if 'choices' in s))
 print('PASS: host note fields and raw scoring/timer settings extracted for all slides')
 print(f'Private output: {out}')
 print('Original QX, Importer, Builder and production source untouched.')
if __name__=='__main__':main()

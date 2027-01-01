// Exercises the actual player script with a controlled browser/fetch harness.
// No external dependencies. Run: node test_network_reconnect.js
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const script = fs.readFileSync(path.join(__dirname,'web/player.html'),'utf8')
  .split('<script>')[1].split('</script>')[0].replace('__ELITE_PLAYER_CODE_UI__','true');
function fixture(saved=true){
 const nodes=new Map(), events=new Map(), docEvents=new Map(), requests=[], timers=new Map();
 let n=0, now=100000;
 const storage=new Map(saved?Object.entries({autoEliteTeamId:'team-1',autoEliteTeamName:'Test team',autoEliteDeviceToken:'secret',autoEliteServerSessionId:'session-1',autoEliteClientId:'client-1'}):[]);
 function node(id){if(!nodes.has(id)){const classes=new Set();nodes.set(id,{textContent:'',innerHTML:'',value:'',dataset:{},disabled:false,hidden:false,inert:false,
  classList:{add:x=>classes.add(x),remove:x=>classes.delete(x),contains:x=>classes.has(x),toggle:(x,v)=>v?classes.add(x):classes.delete(x)},
  listeners:{},addEventListener(k,cb){this.listeners[k]=cb},focus(){},select(){}})}return nodes.get(id)}
 const store=m=>({getItem:k=>m.get(k)||null,setItem:(k,v)=>m.set(k,v),removeItem:k=>m.delete(k)});
 const document={hidden:false,body:node('body'),getElementById:node,addEventListener:(k,cb)=>docEvents.set(k,cb)};
 const navigator={onLine:true};
 const ctx=vm.createContext({document,navigator,window:{addEventListener:(k,cb)=>events.set(k,cb),crypto:null},localStorage:store(storage),sessionStorage:store(new Map()),
  URL,location:{href:'https://example.test/player',replace(){throw Error('Unexpected reload')}},history:{},AbortController,
  Date:class extends Date{static now(){return now}},performance:{now:()=>now},setTimeout:(fn,ms)=>{timers.set(++n,{fn,ms});return n},clearTimeout:id=>timers.delete(id),setInterval:()=>0,console,
  fetch:(url,opts)=>new Promise((resolve,reject)=>{const req={url,opts,respond:(state,ok=true)=>resolve({ok,json:async()=>state}),fail:reject};requests.push(req);opts.signal?.addEventListener('abort',()=>reject(Error('aborted')),{once:true});})});
 const run=x=>vm.runInContext(x,ctx);run(script);
 const team={id:'team-1',name:'Test team',number:1,score:123,active:true,eligible_for_current_question:true};
 const state=(extra={})=>({server_session_id:'session-1',team,player_access_status:'admitted',player_can_rename:false,screen:'question',timer_running:true,timer_remaining:30,round_question_count:6,question_index:2,question_count:24,question:{category:'Test',fixed_points:10,scoring_type:'fixed',question_number:3,question:'Test question?',choices:['One','Two']},network:{game_active:true},outstanding_answer_teams:[],player_action_window:'window-1',...extra});
 const flush=()=>new Promise(resolve=>setImmediate(resolve));
 async function reply(req,st){req.respond({ok:true,state:st});await flush();}
 async function fire(name){events.get(name)();await flush();}
 async function runTimer(delay){const entry=[...timers].find(([,v])=>v.ms===delay);assert.ok(entry,`Missing timer ${delay}`);timers.delete(entry[0]);entry[1].fn();await flush();}
 return {run,node,storage,requests,document,navigator,docEvents,state,flush,reply,fire,runTimer,advance:ms=>now+=ms};
}
(async()=>{
 let f=fixture();
 assert.equal(f.requests.length,1);assert.equal(f.run('connectionReady'),false);
 await f.reply(f.requests[0],f.state());
 assert.equal(f.run('connectionReady'),true);assert.equal(f.node('scoreLabel').textContent,'123 pts');assert.equal(f.node('joinCard').classList.contains('hidden'),true);
 // Phone sleeps; offline action is blocked, storage remains intact.
 f.document.hidden=true;f.docEvents.get('visibilitychange')();
 await f.run('submitAnswer(0)');assert.equal(f.requests.length,1);assert.equal(f.storage.get('autoEliteDeviceToken'),'secret');
 f.document.hidden=false;f.docEvents.get('visibilitychange')();await f.runTimer(0);
 assert.match(f.requests.at(-1).url,/team_id=team-1/);await f.reply(f.requests.at(-1),f.state({team:{...f.state().team,score:144},question_index:3,player_action_window:'window-2'}));
 assert.equal(f.node('scoreLabel').textContent,'144 pts');assert.equal(f.run('teamId'),'team-1');assert.equal(f.run('connectionReady'),true);
 // A lost POST is never replayed; answers remain locked until fresh state.
 const answer=f.run('submitAnswer(1)');const post=f.requests.at(-1);assert.equal(post.url,'/api/answer');assert.equal(JSON.parse(post.opts.body).player_action_window,'window-2');
 assert.equal(f.node('gameCard').inert,true);await f.run('submitAnswer(0)');assert.equal(f.requests.at(-1),post);
 post.fail(Error('network lost'));await answer;await f.flush();const status=f.requests.at(-1);assert.match(status.url,/^\/api\/state/);assert.equal(f.run('connectionReady'),false);
 await f.reply(status,f.state({team_response:{choice_index:1},player_action_window:'window-2'}));assert.equal(f.run('connectionReady'),true);assert.equal(f.node('message').textContent,'Answer locked in.');
 // Offline / online recovery does not erase identity; old poll cannot overwrite current state.
 const pending=f.run('pollOnce()');const old=f.requests.at(-1);
 f.navigator.onLine=false;await f.fire('offline');await pending;assert.equal(old.opts.signal.aborted,true);assert.equal(f.storage.get('autoEliteTeamId'),'team-1');
 f.navigator.onLine=true;await f.fire('online');await f.runTimer(0);await f.reply(f.requests.at(-1),f.state());assert.equal(f.run('connectionReady'),true);
 // Seven-second request timeout leaves credentials intact and retries.
 const stuck=f.run('pollOnce()');const timed=f.requests.at(-1);await f.runTimer(7000);await stuck;assert.equal(timed.opts.signal.aborted,true);assert.equal(f.run('connectionReady'),false);assert.equal(f.storage.get('autoEliteTeamId'),'team-1');
 await f.runTimer(1000);await f.reply(f.requests.at(-1),f.state());assert.equal(f.run('connectionReady'),true);
 // Malformed success does not erase saved credentials.
 const incomplete=f.run('pollOnce()');await f.reply(f.requests.at(-1),{server_session_id:'session-1'});await incomplete;assert.equal(f.storage.get('autoEliteDeviceToken'),'secret');assert.equal(f.run('connectionReady'),false);
 await f.runTimer(1000);await f.reply(f.requests.at(-1),f.state({player_access_status:'code_required'}));assert.equal(f.run('teamId'),'team-1');assert.equal(f.node('joinCard').classList.contains('hidden'),false);
 // New session remains a real registration boundary.
 const next=f.run('pollOnce()');await f.reply(f.requests.at(-1),f.state({server_session_id:'session-2',team:null,player_access_status:'code_required'}));await next;assert.equal(f.run('teamId'),'');assert.equal(f.storage.has('autoEliteDeviceToken'),false);
 // Fresh join persists the real credentials and polls before allowing actions.
 f=fixture(false);await f.reply(f.requests[0],f.state({team:null,player_access_status:'code_required'}));f.node('teamName').value='Test team';f.node('eliteAccessCode').value='ABCDEFGH';
 const join=f.node('joinBtn').listeners.click();const joinPost=f.requests.at(-1);assert.equal(joinPost.url,'/api/join');assert.equal(JSON.parse(joinPost.opts.body).access_code,'ABCDEFGH');
 joinPost.respond({ok:true,team:{...f.state().team,device_token:'new-secret'},server_session_id:'session-1'});await join;await f.flush();assert.equal(f.storage.get('autoEliteDeviceToken'),'new-secret');assert.equal(f.run('connectionReady'),false);await f.reply(f.requests.at(-1),f.state());assert.equal(f.run('connectionReady'),true);assert.equal(f.node('scoreLabel').textContent,'123 pts');
 console.log('PASS: actual player script — saved-team refresh, sleep/resume, offline/online, timeouts, lost POST, expired admission, new session, new join.');
})().catch(e=>{console.error(e);process.exitCode=1});

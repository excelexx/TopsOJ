const README=`Register routes with router('#/interventions',InterventionsPage); call loadInterventions() on startup and if none exist create defaults with createIntervention('delay_gate')`;
const SETTINGS_KEY='interventions';
let settings_cache=null;
let event_log=[];
const INTERVENTION_SCHEMA={required:['id','name','type','config','common','scopes','schedule','telemetry'],types:{id:'string',name:'string',type:'string',config:'object',common:'object',scopes:'object',schedule:'object',telemetry:'object'}};
function uuid(){return Math.random().toString(36).slice(2)+Date.now().toString(36)}
async function loadInterventions(){if(settings_cache)return settings_cache;let raw=await settingsManager.get(SETTINGS_KEY);if(!raw){raw={registry_version:1,items:[],active_id:null};await settingsManager.set(SETTINGS_KEY,raw)}settings_cache=raw;return raw}
async function saveInterventions(state){state.updated_at=Date.now();settings_cache=state;await settingsManager.set(SETTINGS_KEY,state)}
function defaultCommon(){return{strictness:'standard',cooldown_ms:0,retry_limit:0,session_sensitive:false,a11y_mode:false}}
const REGISTRY={
 mental_math:{defaults:{config:{ops:['+','-'],digits:1,count:3,time_ms:30000,pass_ratio:1,error:0,steps:false}},canApply:()=>true},
 delay_gate:{defaults:{config:{base_ms:1000,mode:'linear',max_ms:5000}},canApply:()=>true},
 typing_test:{defaults:{config:{wpm:40,max_errors:5,source:'random',length:20}},canApply:()=>true},
 intent_prompt:{defaults:{config:{prompt:'Why?',min_chars:10,cooldown_ms:0,require_reason:false}},canApply:()=>true},
 quota:{defaults:{config:{minutes:60,visits:3,mode:'soft',reset:'00:00'}},canApply:()=>true},
 rate_limit:{defaults:{config:{minutes:60,visits:10,mode:'soft',reset:'00:00'}},canApply:()=>true},
 redirect:{defaults:{config:{url:'https://example.com',same_tab:true,reader:false}},canApply:()=>true},
 timebox:{defaults:{config:{minutes:5,penalty:'none',daily:0}},canApply:()=>true},
 whitelist:{defaults:{config:{allowed:[],block:true}},canApply:()=>true},
 zen:{defaults:{config:{duration:60,animation:'none',hold:false}},canApply:()=>true}
};
const CHALLENGE_BANK={
 mental_math:{generateProblems(cfg){let ops=cfg.ops,probs=[];for(let i=0;i<cfg.count;i++){let a=Math.floor(Math.random()*Math.pow(10,cfg.digits));let b=Math.floor(Math.random()*Math.pow(10,cfg.digits));let op=ops[Math.floor(Math.random()*ops.length)];let ans=eval(a+op+b);probs.push({a,b,op,answer:ans})}return probs},verify(p,ans){return p.answer==ans}},
 typing_test:{getSample(cfg){let letters='abcdefghijklmnopqrstuvwxyz',res='';for(let i=0;i<cfg.length;i++)res+=letters[Math.floor(Math.random()*letters.length)];return res},measure(input,start,end){let minutes=(end-start)/60000,wpm=input.length/5/minutes;return{wpm,errors:0}}},
 intent_prompt:{check(text,cfg){return text.length>=cfg.min_chars}}
};
function createDefaults(type){let base={id:uuid(),name:type,type,message:'',config:{},common:defaultCommon(),scopes:{global:true,block_sets:[],sites:[]},schedule:[],telemetry:{attempts:0,passes:0,avg_ms_to_pass:0},created_at:Date.now(),updated_at:Date.now()};let reg=REGISTRY[type];if(reg)Object.assign(base,JSON.parse(JSON.stringify(reg.defaults)));return base}
async function createIntervention(type,name){let state=await loadInterventions();let item=createDefaults(type);if(name)item.name=name;let check=validateIntervention(item);if(!check.valid)throw new Error('invalid');state.items.push(item);state.active_id=item.id;await saveInterventions(state);return item}
async function updateIntervention(id,patch){let state=await loadInterventions();let item=state.items.find(x=>x.id===id);if(!item)return null;Object.assign(item,patch,{updated_at:Date.now()});let check=validateIntervention(item);if(!check.valid)throw new Error('invalid');await saveInterventions(state);return item}
async function deleteIntervention(id){let state=await loadInterventions();let idx=state.items.findIndex(x=>x.id===id);if(idx<0)return;state.items.splice(idx,1);if(state.active_id===id)state.active_id=state.items[idx]&&state.items[idx].id;await saveInterventions(state)}
async function duplicateIntervention(id){let state=await loadInterventions();let src=state.items.find(x=>x.id===id);if(!src)return null;let copy=JSON.parse(JSON.stringify(src));copy.id=uuid();copy.name=src.name+' Copy';copy.created_at=Date.now();copy.updated_at=Date.now();state.items.push(copy);state.active_id=copy.id;await saveInterventions(state);return copy}
function exportIntervention(id){let item=settings_cache.items.find(x=>x.id===id);return JSON.stringify(item)}
function exportAllInterventions(){return JSON.stringify(settings_cache)}
function validateIntervention(item){let errs=[],req=INTERVENTION_SCHEMA.required;for(let i=0;i<req.length;i++)if(item[req[i]]===undefined)errs.push(req[i]);let types=INTERVENTION_SCHEMA.types;Object.keys(types).forEach(k=>{if(typeof item[k]!==types[k])errs.push(k)});return{valid:errs.length===0,errors:errs}}
async function importIntervention(json,opt={merge:true}){let item=JSON.parse(json);let check=validateIntervention(item);if(!check.valid)throw new Error('invalid');let state=await loadInterventions();if(!opt.merge)state.items=[];item.id=uuid();state.items.push(item);await saveInterventions(state);return item}
async function importAllInterventions(json,opt={merge:true}){let incoming=JSON.parse(json);if(!Array.isArray(incoming.items))throw new Error('invalid');incoming.items.forEach(i=>{let check=validateIntervention(i);if(!check.valid)throw new Error('invalid')});let state=await loadInterventions();if(opt.merge)state.items=state.items.concat(incoming.items.map(i=>{i.id=uuid();return i}));else state.items=incoming.items;await saveInterventions(state)}
function matchPriority(item,ctx){if(item.scopes.sites&&item.scopes.sites.includes(ctx.url))return 3;if(item.scopes.block_sets&&item.scopes.block_sets.includes(ctx.block_set))return 2;if(item.scopes.global)return 1;return 0}
function inSchedule(item,now){if(!item.schedule||item.schedule.length===0)return true;let d=new Date(now),wd=d.getDay(),t=('0'+d.getHours()).slice(-2)+':'+('0'+d.getMinutes()).slice(-2);return item.schedule.some(s=>s.days.includes(wd)&&t>=s.start&&t<=s.end)}
async function selectInterventionByContext(ctx){let state=await loadInterventions();let candidates=state.items.filter(i=>matchPriority(i,ctx)>0&&inSchedule(i,ctx.now)&&REGISTRY[i.type].canApply(ctx,i));candidates.sort((a,b)=>matchPriority(b,ctx)-matchPriority(a,ctx));let item=candidates[0];if(!item)return{decision:'allow'};if(item.type==='redirect')return{decision:'redirect',url:item.config.url,item};return{decision:'gate',item}}
function GateRenderer(){this.render=function(type,config){return new Promise(res=>{setTimeout(()=>{if(type==='mental_math'){let p=CHALLENGE_BANK.mental_math.generateProblems(config);let pass=CHALLENGE_BANK.mental_math.verify(p[0],p[0].answer);res({passed:pass,meta:{}})}else if(type==='intent_prompt'){let pass=CHALLENGE_BANK.intent_prompt.check('x'.repeat(config.min_chars),config);res({passed:pass,meta:{}})}else if(type==='typing_test'){let s=CHALLENGE_BANK.typing_test.getSample(config);let end=(s.length/5/config.wpm)*60000;let m=CHALLENGE_BANK.typing_test.measure(s,0,end);let pass=m.wpm>=config.wpm&&m.errors<=config.max_errors;res({passed:pass,meta:{wpm:m.wpm}})}else res({passed:true,meta:{}})},0)})}}
const gate_renderer=new GateRenderer();
async function renderGateForDecision(dec){if(dec.decision==='redirect')return{passed:true,meta:{redirect:dec.url}};if(dec.decision!=='gate')return{passed:true,meta:{}};let state=await loadInterventions();let item=state.items.find(x=>x.id===dec.item.id);let start=Date.now();emitEvent('intervention_shown',{id:item.id});let result=await gate_renderer.render(item.type,item.config);let end=Date.now();item.telemetry.attempts++;if(result.passed){item.telemetry.passes++;let total=item.telemetry.avg_ms_to_pass*(item.telemetry.passes-1)+(end-start);item.telemetry.avg_ms_to_pass=total/item.telemetry.passes;emitEvent('intervention_pass',{id:item.id,meta:result.meta})}else{emitEvent('intervention_fail',{id:item.id,meta:result.meta})}item.updated_at=Date.now();await saveInterventions(state);return result}
function emitEvent(name,payload){event_log.push({name,payload})}
module.exports={README,loadInterventions,saveInterventions,createIntervention,updateIntervention,deleteIntervention,duplicateIntervention,exportIntervention,exportAllInterventions,importIntervention,importAllInterventions,selectInterventionByContext,renderGateForDecision,emitEvent,CHALLENGE_BANK,REGISTRY,event_log,validateIntervention,INTERVENTION_SCHEMA}

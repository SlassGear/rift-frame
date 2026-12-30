import {useEffect, useMemo, useState, useSyncExternalStore} from 'react';
import {Environment, EnvironmentPage, explain, type Bridge, type Problem, type Progress, type Text, type Updates} from '@slassgear/libkakunouko-react';
import {textIn, translate, useI18n, type Issue, type Locale, type MessageKey, type Translator} from './i18n';
import type {SetupProgress, State} from './types';

let calls=0;
// Refusals of the worker itself are worded here; the page words those of kakunouko.
let shown:Translator=textIn('en');
let onWarning:(issue:Issue)=>void=()=>{};

const bridge:Bridge={
  async call(method,params={},{progress,signal}={}) {
    const number=++calls;
    const cancel=()=>window.studio.kitCancel(number);
    signal?.addEventListener('abort',cancel,{once:true});
    try {
      const answer=await window.studio.kit(number,method,params,(step:Progress)=>progress?.(step));
      if(answer.problem)throw {...answer.problem,...(answer.notice&&{detail:translate(shown,answer.notice)})} satisfies Problem;
      // An offline bundle can also hold the workshops; they are optional, so a fault there is no failure.
      if(method==='bundle.import'&&answer.result?.warning)onWarning(answer.result.warning);
      return answer.result;
    } finally {signal?.removeEventListener('abort',cancel);}
  },
  chooseFolder:async()=>(await window.studio.choose('folder'))[0]??null,
  chooseFile:async()=>(await window.studio.choose('file'))[0]??null,
  saveFile:name=>window.studio.saveAs(name),
};

const both=(key:MessageKey):Text=>({'zh-CN':textIn('zh-CN')(key),en:textIn('en')(key)});
const feature=(id:string,title:MessageKey,note:MessageKey)=>({id,title:both(title),note:both(note)});

/** What to install for tela on this computer; nothing when its graphics card cannot run it or it needs nothing. */
export function telaFeature(state:State) {
  const tela=state.engine?.tela;
  // A folder of an earlier version or of a developer runs without the pack.
  return tela&&!tela.issue&&!tela.development&&!tela.earlier?tela.feature:null;
}

let environment:Environment|undefined;

/** One for the whole window: a download goes on while the settings are closed. */
function environmentOf(state:State) {
  const tela=telaFeature(state);
  environment??=new Environment(bridge,[
    feature('runtime','settings.runtime','environment.runtimeNote'),
    feature('h3','settings.weights','environment.weightsNote'),
    ...(tela?[feature(tela,'engine.telaStep','engine.telaHelp')]:[]),
    feature('video-tools','environment.videoTools','environment.videoToolsNote'),
    feature('reference-motion','modelGroup.reference-motion','modelGroup.reference-motionHelp'),
    feature('reference-video','modelGroup.reference-video','modelGroup.reference-videoHelp'),
  ]);
  return environment;
}

const never=()=>()=>undefined;
const optional=new Set(['reference-motion','reference-video']);
const changesH3=new Set(['install','repair','move','import','clean']);

/** Installing for H3: the task that runs, how it ended, and what is still to download. */
export function useEnvironmentState(state:State|undefined) {
  const env=state&&environmentOf(state);
  const now=useSyncExternalStore(env?env.subscribe:never,()=>env?.snapshot);
  const task=now?.task;
  return {env,now,pending:!!task&&changesH3.has(task.name)&&!optional.has(task.feature??'')};
}

/** Installs one after the other; stops at the first that fails or is cancelled. */
export async function installAll(env:Environment,features:string[]) {
  for(const id of features)if(await env.install(id)===undefined)return;
}

export function taskProgress(progress:Progress|null):SetupProgress {
  if(!progress)return {key:'progress.prepareDownload'};
  return {key:`progress.kit.${progress.stage}`,values:{file:progress.file??progress.component??''},bytes_done:progress.bytes_done,
    bytes_total:progress.bytes_total,rate:progress.rate,step:progress.step,steps:progress.steps};
}

const APPS={'rift-frame':'Rift Frame','shot-rail':'Shot Rail','silent-cartographer':'The Silent Cartographer','tape-deck':'Tape Deck'};
const NAMES:Record<string,Text>={'comfy-runtime-cu130':both('environment.runtimePack'),tela:both('engine.telaStep'),
  'tela-rtx20':both('environment.telaRtx20'),'ffmpeg-lgpl':both('environment.videoTools')};

export function Components({state,warn}:{state:State;warn:(issue:Issue)=>void}) {
  const {t,locale}=useI18n();
  shown=t;
  onWarning=warn;
  return <div className="environment" data-testid="environment">
    <EnvironmentPage env={environmentOf(state)} locale={locale} names={NAMES} apps={APPS} logs={state.logs}/>
  </div>;
}

export const problemText=(problem:Problem,locale:Locale)=>problem.detail&&problem.key==='app.failed'?problem.detail:explain(problem,locale);

/** App updates through kakunouko: undefined until the app said whether they are on, null when they are off. */
export function useAppUpdates() {
  const [on,setOn]=useState<boolean>();
  useEffect(()=>{void window.studio.update('get').then(value=>setOn(!!value),()=>setOn(false));},[]);
  return useMemo(():Updates|null|undefined=>on?{
    get:()=>window.studio.update('get') as ReturnType<Updates['get']>,
    onChange:window.studio.onUpdateChanged,
    check:()=>window.studio.update('check'),
    download:()=>window.studio.update('download'),
    cancel:()=>window.studio.update('cancel'),
    installAndRestart:()=>window.studio.update('installAndRestart'),
    prepareGoBack:()=>window.studio.update('prepareGoBack'),
    openDownloadPage:()=>window.studio.openOfflineDownloads(),
  }:on===false?null:undefined,[on]);
}

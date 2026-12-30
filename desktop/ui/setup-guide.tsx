import {useState} from 'react';
import {bytes} from '@slassgear/libkakunouko-react';
import {DownloadIcon, ExternalLinkIcon, Settings2Icon} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {engineName} from './engine-settings';
import {Components, installAll, telaFeature, useEnvironmentState} from './environment';
import {CartridgeLoading} from './cartridge-loading';
import {translate, useI18n, type Issue} from './i18n';
import {duration} from './job-progress';
import type {Invoke, SetupNotice, SetupProgress, State} from './types';

export function formatBytes(value:number) {
  if(value>=1e9)return `${(value/1e9).toFixed(value>=1e11?0:1)} GB`;
  if(value>=1e6)return `${(value/1e6).toFixed(0)} MB`;
  return `${Math.max(0,Math.round(value/1e3))} KB`;
}

export function ProgressLine({progress,onCancel}:{progress:SetupProgress;onCancel?:()=>void}) {
  const {t}=useI18n();
  const total=progress.bytes_total??0, done=progress.bytes_done??0, rate=progress.rate??0;
  const parts=[translate(t,progress)];
  if(total)parts.push(`${formatBytes(done)} / ${formatBytes(total)}`);
  if(rate>0)parts.push(`${formatBytes(rate)}/s`);
  if(rate>0&&total>done)parts.push(t('setup.remaining',{time:duration(t,(total-done)/rate)}));
  return <div className="setup-progress" role="status">
    {(progress.steps??1)>1&&<small>{t('setup.step',{step:progress.step??1,steps:progress.steps??1})}</small>}
    <progress max={total||1} value={total?done:undefined}/>
    <span>{parts.join(' · ')}</span>
    {onCancel&&progress.cancellable!==false&&<Button size="sm" variant="ghost" onClick={onCancel}>{t('setup.cancel')}</Button>}
  </div>;
}

export function h3DisplayPhase(state:State|undefined,pending:boolean) {
  return pending?'preparing':state?.h3?.phase??'checking';
}

/** How far H3 is and what it still needs, and below it the page for everything that can be installed. */
export function SetupGuide({state,run,notice,warn}:{state:State;run:Invoke;notice?:SetupNotice;warn:(issue:Issue)=>void}) {
  const {t}=useI18n();
  const {pending}=useEnvironmentState(state);
  const phase=h3DisplayPhase(state,pending);
  const issue=state.h3&&'issue' in state.h3?state.h3.issue:undefined;
  // Models for H3 that wait are explained below; without any, optional ones may still wait for the same folder.
  const waiting=state.models.waiting?null:Object.values(state.model_groups).find(group=>group.waiting)?.waiting;
  const showIssue=phase==='failed'||(phase==='blocked'&&!!issue&&['h3Setup.invalidRuntime','h3Setup.componentsFailed'].includes(issue.key));
  return <>
    <section className="setup-guide" aria-labelledby="setup-guide-title" data-phase={phase}>
      <div className="setup-heading">
        <h3 id="setup-guide-title">{t(phase==='ready'?'setup.readyTitle':'setup.title')}</h3>
        {phase!=='ready'&&<span className="setup-phase" role="status">{t(`h3Setup.${phase}`)}</span>}
      </div>
      {showIssue&&issue&&<SetupFeedback feedback={{error:true,issue}}/>}
      {state.legacy_shutdown_failed&&<p className="notice" role="alert">{t('error.legacyBusy')}</p>}
      {notice&&<SetupFeedback feedback={notice}/>}
      {phase!=='preparing'&&<SetupEntry state={state} phase={phase} onRetry={()=>void run('h3.check')}/>}
      {state.pack.local&&<details className="setup-disclosure setup-advanced">
        <summary><Settings2Icon aria-hidden/>{t('setup.localRuntime')}</summary>
        <LocalRuntime state={state} run={run} busy={phase==='preparing'||!state.models.selectable}/>
      </details>}
    </section>
    {waiting&&<p className="notice setup-away" role="status">{t(waiting.key==='location.offline'?'h3Setup.modelFolderAway':'h3Setup.modelFolderBusy',
      {folder:waiting.folder})}</p>}
    <Components state={state} warn={warn}/>
  </>;
}

function SetupFeedback({feedback}:{feedback:SetupNotice}) {
  const {t}=useI18n();
  const {error,issue,warning}=feedback;
  return <div className="notice setup-feedback" role={error?'alert':'status'}>
    <span>{translate(t,issue)}</span>
    {warning&&<p>{translate(t,warning)}</p>}
    {(issue.detail||warning?.detail)&&<details className="diagnostics">
      <summary>{t('error.details')}</summary><p>{issue.detail??warning?.detail}</p>
    </details>}
  </div>;
}

function SetupEntry({state,phase,onRetry}:{state:State;phase:ReturnType<typeof h3DisplayPhase>;onRetry:()=>void}) {
  const {t}=useI18n();
  const {env,now}=useEnvironmentState(state);
  const [helpError,setHelpError]=useState(false);
  const missingRuntime=!state.pack.ready, missingModels=!state.models.ready;
  const readyFiles=!missingRuntime&&!missingModels;
  const engine=engineName(state.engine);
  const getBundle=async()=>{
    setHelpError(false);
    try {if(!await window.studio.openOfflineDownloads())setHelpError(true);}
    catch {setHelpError(true);}
  };
  if(phase==='ready'||phase==='failed'||phase==='starting'||readyFiles)return <div className="setup-compact">
    {phase==='ready'&&<p>{t('setup.readyBody')}</p>}
    {phase==='starting'&&<CartridgeLoading compact state="loading"
      label={t('loading.engineStarting',{engine})} detail={t('setup.startingBody')}/>}
    {phase==='failed'&&<CartridgeLoading compact state="failed"
      label={t('loading.engineFailed',{engine})}/>}
    {phase==='blocked'&&readyFiles&&<p>{t('h3Setup.resourcesFound')}</p>}
    {(phase==='failed'||phase==='blocked')&&<>
      <Button disabled={!state.models.selectable} title={state.models.selectable?undefined:t('h3Setup.configurationBusy')}
        onClick={onRetry}>{t('setup.retryStart')}</Button>
      {!state.models.selectable&&<p className="blocked-hint" role="status">{t('h3Setup.configurationBusy')}</p>}
    </>}
  </div>;
  const tela=state.engine?.engine==='tela'&&!state.engine.tela.ready?telaFeature(state):null;
  const needed=[...(tela?[tela]:[]),...(missingRuntime?['runtime']:[]),...(missingModels?['h3']:[])];
  const waiting=missingModels?state.models.waiting:null;
  // Files on a disk that is not connected are not downloaded again, nor those that wait for another tool.
  const away=needed.filter(id=>now?.features[id]?.some(row=>row.state==='offline')
    ||id==='h3'&&(waiting||state.models.files.some(file=>file.status==='unreadable')));
  const features=needed.filter(id=>!away.includes(id));
  const awayFolders=now?[...now.locations.models,...now.locations.components].filter(place=>!place.connected).map(place=>place.path):[];
  const rows=new Map(features.flatMap(id=>now?.features[id]??[]).map(row=>[row.id,row]));
  const download=[...rows.values()].reduce((sum,row)=>sum+row.download_bytes,0);
  return <>
    {waiting&&state.models.issue&&<p className="notice setup-away" role="alert">{translate(t,state.models.issue)}</p>}
    {away.some(id=>id!=='h3'||!waiting)&&<div className="notice setup-away" role="alert">
      {/* kakunouko names folders, but not the place of a single file that the user chose. */}
      <p>{!awayFolders.length&&away.includes('h3')&&state.models.issue?translate(t,state.models.issue):t('setup.diskAway')}</p>
      {awayFolders.map(folder=><code key={folder}>{folder}</code>)}</div>}
    {phase==='blocked'&&!away.length&&<p className="setup-missing">{t(missingRuntime&&missingModels?'setup.needBoth':
      missingRuntime?'h3Setup.runtimeMissing':'h3Setup.modelsMissing',{count:state.models.files.filter(file=>file.status!=='found').length})}</p>}
    {features.length>0&&<div className="setup-online">
      <Button disabled={!env||!!now?.task} onClick={()=>env&&void installAll(env,features)}>
        <DownloadIcon aria-hidden/>{t('setup.onlineAction')}</Button>
      {download>0&&<small>{t('setup.downloadEstimate',{size:bytes(download)})}</small>}
    </div>}
    {features.length>0&&<p className="setup-offline">{t('setup.offlineHint')}
      <Button size="sm" variant="link" onClick={()=>void getBundle()}>{t('setup.getBundle')}<ExternalLinkIcon aria-hidden/></Button></p>}
    {helpError&&<p role="alert" className="notice">{t('setup.openDownloadsFailed')}</p>}
  </>;
}

/** Only in a checkout: an environment of the developer instead of the pack. */
function LocalRuntime({state,run,busy}:{state:State;run:Invoke;busy:boolean}) {
  const {t}=useI18n();
  const {pack}=state;
  return <div className="setup-group">
    {pack.path&&pack.source?<p className="runtime-path">
      <span>{t(`settings.runtimeSource.${pack.source}`)}</span>
      <code title={pack.path}>{pack.path}</code>
    </p>:<p>{t('settings.runtimeNotFound')}</p>}
    <div className="inline wrap">
      <Button variant="outline" size="sm" disabled={busy}
        onClick={()=>void run('runtime.select',{kind:'folder'})}>{t('settings.chooseRuntimeFolder')}</Button>
      <Button variant="outline" size="sm" disabled={busy}
        onClick={()=>void run('runtime.select',{kind:'json'})}>{t('settings.chooseRuntimeConfig')}</Button>
      {pack.source==='manual'&&<Button variant="ghost" size="sm" disabled={busy}
        onClick={()=>void run('runtime.auto')}>{t('settings.useAutomaticRuntime')}</Button>}
    </div>
    <p>{t('settings.localRuntimeDescription')}</p>
  </div>;
}

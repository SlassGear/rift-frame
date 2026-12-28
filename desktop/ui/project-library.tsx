import {useId, useMemo, useRef, useState, type FormEvent} from 'react';
import {ArrowRightIcon, BoxesIcon, ChevronDownIcon, DownloadIcon, FileUpIcon, InfoIcon, MoreHorizontalIcon, PencilIcon,
  PlayIcon, PlusIcon, RefreshCwIcon, SearchIcon, SlidersHorizontalIcon, Trash2Icon, XIcon} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Checkbox} from '@/components/ui/checkbox';
import {Label} from '@/components/ui/label';
import {Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle} from '@/components/ui/dialog';
import {DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger} from '@/components/ui/dropdown-menu';
import {Input} from '@/components/ui/input';
import {Tabs, TabsContent, TabsList, TabsTrigger} from '@/components/ui/tabs';
import {Tooltip, TooltipContent, TooltipProvider, TooltipTrigger} from '@/components/ui/tooltip';
import {Field} from './field';
import {NativeSelect} from '@/components/ui/native-select';
import {translate, useI18n, type Issue} from './i18n';
import {formatBytes, ProgressLine} from './setup-guide';
import {type LibraryFacet, type LibraryFacets, type LibraryVersion, type Project, type SavedCase,
  type State} from './types';

type Mode = 'template'|'example';
export type TemplateChoice = 'recommended'|'basic'|'original';
type Share = {id:string; revision:number; name:string; summary:string; author:string; license:string; example:boolean;
  include_video:boolean};
type Entry = {id:string; versions:LibraryVersion[]};
/** The shelf of entries the site has not placed; the command line calls it the same. */
export const OTHER = 'other';

const preview=(id:string,revision:number)=>'studio-asset://library/preview?'+new URLSearchParams({id,revision:String(revision)});
const minePreview=(id:string)=>'studio-asset://library/preview?'+new URLSearchParams({id,mine:'1'});

/** Name or summary, in either language, contains the text: the same test as `library list --search`. */
export function matches(row:{name?:Record<string,string>|null;summary?:Record<string,string>|null}, text:string) {
  const wanted=text.trim().toLocaleLowerCase();
  return !wanted||[row.name,row.summary].some(field=>Object.values(field??{}).some(value=>value.toLocaleLowerCase().includes(wanted)));
}

/** Above both tabs: prominent primary CTA for the user's own character, with progressive disclosure for motion presets. */
function NewProjectCard({template,onTemplateChange,busy,onNew}:{template:TemplateChoice;onTemplateChange:(value:TemplateChoice)=>void;
  busy:boolean;onNew:()=>void}) {
  const {t}=useI18n();
  const body=useId();  // the gallery can show twice (home page and the New project dialog)
  const optionsId=useId();
  const [optionsOpen,setOptionsOpen]=useState(false);
  const blank=template==='original';
  const customized=template!=='recommended';
  const presetLabel=t(`library.presetShort.${template}`);
  return <div className="library-start" data-customized={customized||undefined}>
    <div className="new-project-bar">
      <button className="new-project-row" type="button" disabled={busy} title={busy?t('library.busy'):undefined} onClick={onNew}
        aria-label={t('library.newOwn')} aria-describedby={body}>
        <span className="new-project-icon"><PlusIcon aria-hidden/></span>
        <span className="new-project-copy">
          <strong>{t('library.newOwn')}</strong>
          <small id={body}>{t(blank?'library.newBlankBody':'library.newOwnBody')}</small>
        </span>
        <span className="new-project-cta" aria-hidden>{t('library.newAction')}<ArrowRightIcon/></span>
      </button>
      <button type="button" className="new-project-preset-toggle" aria-expanded={optionsOpen} aria-controls={optionsId}
        data-customized={customized||undefined} onClick={()=>setOptionsOpen(open=>!open)}>
        <SlidersHorizontalIcon aria-hidden/>
        <span>{t('library.presetTrigger',{mode:presetLabel})}</span>
        <ChevronDownIcon className="disclosure-chevron" aria-hidden/>
      </button>
    </div>
    {optionsOpen&&<div id={optionsId} className="new-project-options">
      <label className="project-template">{t('welcome.motionTemplate')}
        <NativeSelect aria-label={t('welcome.motionTemplate')} value={template}
          onChange={event=>onTemplateChange(event.target.value as TemplateChoice)}>
          <option value="recommended">{t('welcome.recommendedMotions')}</option>
          <option value="basic">{t('welcome.basicMotions')}</option>
          <option value="original">{t('welcome.authoredMotions')}</option>
        </NativeSelect>
      </label>
      <small className="new-project-options-hint muted">{t(`library.presetHint.${template}`)}</small>
    </div>}
  </div>;
}

function LibraryCard({entry,state,busy,chosen,choose,onOpen}:{entry:Entry;state?:State;busy:boolean;chosen?:number;
  choose:(revision:number)=>void;onOpen:(version:LibraryVersion,mode:Mode)=>void}) {
  const {t,locale}=useI18n();
  const detailsId=useId();
  const [detailsOpen,setDetailsOpen]=useState(false);
  const {id,versions}=entry;
  const row=versions.find(v=>v.revision===chosen)??
    versions.find(v=>v.compatible&&v.example_cached)??versions.find(v=>v.compatible&&v.template_cached)??
    versions.find(v=>v.compatible)??versions[0];
  const title=row.name[locale];
  const summary=row.summary?.[locale]??'';
  const canUse=row.compatible&&(row.listed||row.template_cached);
  const canExample=row.compatible&&row.example&&(row.listed||row.example_cached);
  // Say why a card cannot be used: an older Studio, a project not downloaded while offline, or a library task running.
  const why=(ok:boolean)=>ok?(busy?t('library.busy'):undefined):
    !row.compatible?t('library.needsVersion',{version:row.min_studio??''}):t('library.needsOnline');
  const label=(version:LibraryVersion)=>t(version.template_cached?'library.cachedRev':'library.onlineRev',{revision:version.revision});
  const templateSize=row.template_cached?t('library.cached'):formatBytes(row.template_bytes??0);
  const exampleBytes=(row.template_cached?0:row.template_bytes??0)+(row.example_bytes??0);
  const exampleSize=!row.example?'—':row.example_cached?t('library.cached'):formatBytes(exampleBytes);
  const credit=row.author||t('library.sourceDefault');
  const metaLine=`${credit} · ${t('library.revTag',{revision:row.revision})}`;
  const creditTooltip=[row.author,row.license].filter(Boolean).join(' · ')||label(row);
  return <article className="preset-card library-card" data-library-id={id}>
    <button className="library-template" type="button" disabled={busy||!canUse} title={why(!!canUse)} onClick={()=>onOpen(row,'template')}>
      {row.preview?<div className="preset-art"><img loading="lazy" src={preview(id,row.revision)} alt=""/></div>:
        <div className="preset-art library-no-art"><BoxesIcon aria-hidden/></div>}
      <span className="preset-footer"><span><strong title={title}>{title}</strong>
        <small>{t('library.useTemplate')} · {templateSize}</small>
        {state?.h3?.phase!=='ready'&&<small className="needs-h3">{t('start.needsH3')}</small>}</span>
        {!row.template_cached?<DownloadIcon/>:<ArrowRightIcon/>}</span>
    </button>
    <div className="library-card-actions">
      {summary&&<p className="library-summary" title={summary}>{summary}</p>}
      <div className="library-meta-row">
        {versions.length>1?<div className="library-rev-select">
          <span className="library-meta-text" title={credit}>{credit}</span>
          <NativeSelect aria-label={t('library.versionFor',{name:title})}
            value={row.revision} onChange={event=>choose(Number(event.target.value))}>
            {versions.map(v=><option value={v.revision} key={v.revision}>{label(v)}</option>)}
          </NativeSelect>
        </div>:<span className="library-meta-text" title={metaLine}>{metaLine}</span>}
        <Tooltip>
          <TooltipTrigger asChild>
            <Button type="button" variant="ghost" size="icon-sm" className="library-info-btn"
              aria-label={t('library.detailsFor',{name:title})} aria-expanded={detailsOpen} aria-controls={detailsId}
              onClick={()=>setDetailsOpen(open=>!open)}>
              <InfoIcon aria-hidden/>
            </Button>
          </TooltipTrigger>
          <TooltipContent side="top" className="library-tooltip">{creditTooltip}</TooltipContent>
        </Tooltip>
      </div>
      {detailsOpen&&<div id={detailsId} className="library-details">
        {summary&&<p className="library-details-summary">{summary}</p>}
        {(row.author||row.license)&&<div>
          <span className="library-details-label">{t('library.detailsCredit')}</span>
          <p>{[row.author,row.license].filter(Boolean).join(' · ')}</p>
        </div>}
        <div>
          <span className="library-details-label">{t('library.detailsVersion')}</span>
          <p>{label(row)} · {t('library.sizes',{template:templateSize,example:exampleSize})}</p>
        </div>
      </div>}
      {!row.compatible&&<small className="notice">{t('library.needsVersion',{version:row.min_studio??''})}</small>}
      {row.compatible&&!canUse&&<small className="notice">{t('library.needsOnline')}</small>}
      {row.example&&<div className="library-card-footer">
        <Button variant="outline" size="sm" className="library-example-btn" disabled={busy||!canExample} title={why(!!canExample)}
          aria-label={t('welcome.openSample',{name:title})} onClick={()=>onOpen(row,'example')}>
          {row.example_cached?<PlayIcon/>:<DownloadIcon/>}
          {row.example_cached?t('library.openExample'):t('library.downloadExampleShort',{size:formatBytes(exampleBytes)})}
        </Button>
      </div>}
    </div>
  </article>;
}

/** One row of filters: one choice at a time, with how many entries each would show. */
function FacetRow({label,facets,value,counts,total,onChange}:{label:string;facets:LibraryFacet[];value:string;
  counts:Record<string,number>;total:number;onChange:(value:string)=>void}) {
  const {t,locale}=useI18n();
  const chip=(id:string,name:string,count:number)=><button type="button" key={id} className="facet-chip" aria-pressed={value===id}
    disabled={!count&&value!==id} onClick={()=>onChange(id)}>{name}<span className="facet-count">{count}</span></button>;
  return <div className="facet-row" role="group" aria-label={label}>
    <span className="facet-label" aria-hidden>{label}</span>
    {chip('all',t('library.all'),total)}
    {facets.map(facet=>chip(facet.id,facet.name[locale],counts[facet.id]??0))}
  </div>;
}

function placementOf(facets:LibraryFacets|null|undefined, id:string) {
  return facets?.placement[id]??{theme:null,motion:[]};
}

function CaseCard({row,busy,onOpen,onRename,onRemove}:{row:SavedCase;busy:boolean;onOpen:(row:SavedCase,mode:Mode)=>void;
  onRename:(row:SavedCase)=>void;onRemove:(row:SavedCase)=>void}) {
  const {t,locale}=useI18n();
  const detailsId=useId();
  const [detailsOpen,setDetailsOpen]=useState(false);
  const title=row.name[locale];
  const summary=row.summary[locale];
  const blocked=!row.compatible?t('library.needsVersion',{version:row.min_studio}):busy?t('library.busy'):undefined;
  const saved=new Date(row.updated*1000).toLocaleDateString(locale,{year:'numeric',month:'short',day:'numeric'});
  const totalSize=formatBytes(row.template_bytes+row.example_bytes);
  const originLine=t(row.origin==='import'?'library.caseImported':'library.caseSaved',{date:saved});
  const hasCredit=row.origin==='import'&&Boolean(row.author||row.license);
  const creditTooltip=[row.author,row.license].filter(Boolean).join(' · ');
  const hasDetails=hasCredit||Boolean(summary);
  const infoTooltip=creditTooltip||summary;
  const renaming=useRef(false);
  return <article className="preset-card library-card" data-case-id={row.id}>
    <button className="library-template" type="button" disabled={busy||!row.compatible} title={blocked}
      onClick={()=>onOpen(row,'template')}>
      {row.preview?<div className="preset-art"><img loading="lazy" src={minePreview(row.id)} alt=""/></div>:
        <div className="preset-art library-no-art"><BoxesIcon aria-hidden/></div>}
      <span className="preset-footer"><span><strong title={title}>{title}</strong>
        <small>{t('library.useTemplate')} · {totalSize}</small></span><ArrowRightIcon/></span>
    </button>
    <div className="library-card-actions">
      {summary&&<p className="library-summary" title={summary}>{summary}</p>}
      <div className="library-meta-row">
        <span className="library-meta-text" title={originLine}>{originLine}</span>
        {hasDetails&&<Tooltip>
          <TooltipTrigger asChild>
            <Button type="button" variant="ghost" size="icon-sm" className="library-info-btn"
              aria-label={t('library.detailsFor',{name:title})} aria-expanded={detailsOpen} aria-controls={detailsId}
              onClick={()=>setDetailsOpen(open=>!open)}>
              <InfoIcon aria-hidden/>
            </Button>
          </TooltipTrigger>
          <TooltipContent side="top" className="library-tooltip">{infoTooltip}</TooltipContent>
        </Tooltip>}
      </div>
      {detailsOpen&&hasDetails&&<div id={detailsId} className="library-details">
        {summary&&<p className="library-details-summary">{summary}</p>}
        {hasCredit&&<div>
          <span className="library-details-label">{t('library.detailsCredit')}</span>
          <p>{creditTooltip}</p>
        </div>}
      </div>}
      {!row.compatible&&<small className="notice">{t('library.needsVersion',{version:row.min_studio})}</small>}
      <div className="library-card-footer">
        {row.example&&<Button variant="outline" size="sm" className="library-example-btn" disabled={busy||!row.compatible} title={blocked}
          aria-label={t('library.openCaseResults',{name:title})} onClick={()=>onOpen(row,'example')}>
          <PlayIcon/>{t('library.openResults')}</Button>}
        <DropdownMenu>
          <DropdownMenuTrigger asChild><Button variant="ghost" size="icon-sm" className="library-more-btn" disabled={busy}
            aria-label={t('library.caseActions',{name:title})}><MoreHorizontalIcon/></Button></DropdownMenuTrigger>
          {/* Rename opens a dialog; giving focus back to the button would close it again. Escape still returns it. */}
          <DropdownMenuContent align="start" onCloseAutoFocus={event=>{if(renaming.current)event.preventDefault();renaming.current=false;}}>
            <DropdownMenuItem onSelect={()=>{renaming.current=true;onRename(row);}}><PencilIcon/>{t('library.rename')}</DropdownMenuItem>
            <DropdownMenuItem variant="destructive" onSelect={()=>onRemove(row)}><Trash2Icon/>{t('library.remove')}</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  </article>;
}

function RenameDialog({row,close,save}:{row:SavedCase;close:()=>void;save:(name:string,summary:string)=>Promise<void>}) {
  const {t,locale}=useI18n();
  const [name,setName]=useState(row.name[locale]), [summary,setSummary]=useState(row.summary[locale]);
  const [issue,setIssue]=useState<Issue>();
  const submit=async(event:FormEvent)=>{
    event.preventDefault();
    setIssue(undefined);
    // The gallery behind the dialog cannot show why it failed.
    try {await save(name,summary);close();} catch(error){setIssue(error as Issue);}
  };
  return <Dialog open onOpenChange={open=>{if(!open)close();}}>
    <DialogContent className="library-share">
      <DialogHeader><DialogTitle>{t('library.renameTitle')}</DialogTitle></DialogHeader>
      <form onSubmit={event=>void submit(event)} className="import-fields">
        <Field label={t('library.caseName')} need="required"><Input value={name} required maxLength={120}
          onChange={event=>setName(event.target.value)}/></Field>
        <Field label={t('library.field.summary')} need="optional"><Input value={summary} maxLength={360}
          onChange={event=>setSummary(event.target.value)}/></Field>
        {issue&&<p role="alert" className="notice">{translate(t,issue)}</p>}
        <Button type="submit">{t('library.renameSave')}</Button>
      </form>
    </DialogContent>
  </Dialog>;
}

function MyCases({cases,search,busy,onOpen,onImport,onRename,onRemove}:{cases:SavedCase[];search:string;busy:boolean;
  onOpen:(row:SavedCase,mode:Mode)=>void;onImport:()=>void;onRename:(row:SavedCase,name:string,summary:string)=>Promise<void>;
  onRemove:(row:SavedCase)=>void}) {
  const {t}=useI18n();
  const [renaming,setRenaming]=useState<SavedCase>();
  const shown=cases.filter(row=>matches(row,search));
  return <>
    <div className="mine-toolbar"><p className="muted">{t('library.mineIntro')}</p>
      <Button variant="outline" size="sm" disabled={busy} title={busy?t('library.busy'):undefined} onClick={onImport}>
        <FileUpIcon/>{t('library.importShare')}</Button></div>
    {!cases.length?<div className="library-empty" role="status"><p>{t('library.mineEmpty')}</p></div>:
      !shown.length?<div className="library-empty" role="status"><p>{t('library.noMatch')}</p></div>:
      <div className="preset-gallery">{shown.map(row=><CaseCard key={row.id} row={row} busy={busy} onOpen={onOpen}
        onRename={setRenaming} onRemove={onRemove}/>)}</div>}
    {renaming&&<RenameDialog row={renaming} close={()=>setRenaming(undefined)} save={(name,summary)=>onRename(renaming,name,summary)}/>}
  </>;
}

export type CaseActions = {open:(row:SavedCase,mode:Mode)=>void; import:()=>Promise<boolean>;
  /** Throws the worker's issue, for the rename dialog to show. */
  rename:(row:SavedCase,name:string,summary:string)=>Promise<void>; remove:(row:SavedCase)=>void};

export function LibraryGallery({state,busy,refresh,onOpen,onNew,template,onTemplateChange,issue,cases,inDialog=false}:{
  state?:State;busy:boolean;refresh:()=>void;onOpen:(version:LibraryVersion,mode:Mode)=>void;onNew:()=>void;
  template:TemplateChoice;onTemplateChange:(value:TemplateChoice)=>void;issue?:Issue;cases:CaseActions;inDialog?:boolean}) {
  const {t,locale}=useI18n();
  const library=state?.library;
  const entries=library?.items??[];
  const facets=library?.facets;
  const mine=library?.mine??[];
  const [tab,setTab]=useState('official');
  const [search,setSearch]=useState('');
  const [theme,setTheme]=useState('all');
  const [motion,setMotion]=useState('all');
  const [filtersOpen,setFiltersOpen]=useState(false);
  const [chosen,setChosen]=useState<Record<string,number>>({});
  const searchId=useId();
  const filtersId=useId();

  const found=useMemo(()=>entries.filter(entry=>entry.versions.some(version=>matches(version,search))),[entries,search]);
  const themeOf=(id:string)=>placementOf(facets,id).theme??OTHER;
  const themes=useMemo(()=>{
    if(!facets)return [];
    const listed=facets.theme.filter(row=>entries.some(entry=>themeOf(entry.id)===row.id));
    return entries.some(entry=>themeOf(entry.id)===OTHER)?[...listed,{id:OTHER,name:{en:t('library.otherTheme'),'zh-CN':t('library.otherTheme')}}]:listed;
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[facets,entries,locale]);
  const motions=useMemo(()=>facets?.motion.filter(row=>entries.some(entry=>placementOf(facets,entry.id).motion.includes(row.id)))??[],[facets,entries]);
  const hasFacets=Boolean(facets&&entries.length>0);
  const byTheme=(entry:Entry)=>!hasFacets||theme==='all'||themeOf(entry.id)===theme;
  const byMotion=(entry:Entry)=>!hasFacets||motion==='all'||placementOf(facets,entry.id).motion.includes(motion);
  const shown=found.filter(entry=>byTheme(entry)&&byMotion(entry));
  const count=(rows:Entry[],key:(entry:Entry)=>string[])=>rows.reduce<Record<string,number>>((sum,entry)=>{
    for(const value of key(entry))sum[value]=(sum[value]??0)+1;
    return sum;
  },{});
  const activeFilterCount=hasFacets?(theme!=='all'?1:0)+(motion!=='all'?1:0):0;
  const showFilters=tab==='official'&&hasFacets&&filtersOpen;
  const filtered=activeFilterCount>0||!!search.trim();
  const clearFilters=()=>{setTheme('all');setMotion('all');};
  const clearAll=()=>{clearFilters();setSearch('');};
  const refreshing=library?.status==='refreshing';
  const refreshLabel=t(refreshing?'library.refreshing':'library.refresh');
  const card=(entry:Entry)=><LibraryCard key={entry.id} entry={entry} state={state} busy={busy} chosen={chosen[entry.id]}
    choose={revision=>setChosen({...chosen,[entry.id]:revision})} onOpen={onOpen}/>;
  const offline=library?.status==='offline'&&<p role="status" className="muted library-offline">{t('library.offlineStatus')}</p>;

  return <TooltipProvider delayDuration={200}>
    <section className={inDialog?'welcome-presets project-library project-library-dialog':'welcome-presets project-library'}
      aria-label={t('library.title')}>
      {!inDialog&&<div className="library-heading">
        <div><h2>{t('library.title')}</h2><p className="muted">{t('library.intro')}</p></div>
      </div>}
      {issue&&<p role="alert" className="notice">{translate(t,issue)}</p>}
      {library?.progress&&<ProgressLine progress={library.progress} onCancel={()=>void window.studio.call('library.cancel')}/>}
      <NewProjectCard template={template} onTemplateChange={onTemplateChange} busy={busy} onNew={onNew}/>
      <Tabs value={tab} onValueChange={setTab} className="library-tabs">
        <div className="library-toolbar">
          <TabsList variant="line">
            <TabsTrigger value="official">{t('library.official')}</TabsTrigger>
            <TabsTrigger value="mine">{t('library.mine')}<span className="facet-count">{mine.length}</span></TabsTrigger>
          </TabsList>
          <div className="library-tools">
            <div className="library-search"><SearchIcon aria-hidden/><Label htmlFor={searchId} className="sr-only">{t('library.search')}</Label>
              {/* Escape clears the text first; the New project dialog closes only on an empty box. */}
              <Input id={searchId} type="search" value={search} placeholder={t('library.search')} onChange={event=>setSearch(event.target.value)}
                onKeyDown={event=>{if(event.key==='Escape'&&search){event.preventDefault();setSearch('');}}}/></div>
            {tab==='official'&&hasFacets&&<Button type="button" variant="outline" size="sm"
              className="library-filter-toggle" aria-expanded={showFilters} aria-controls={filtersId}
              data-active={activeFilterCount>0||undefined}
              onClick={()=>setFiltersOpen(open=>!open)}>
              <SlidersHorizontalIcon aria-hidden/>
              {t('library.filters')}
              {activeFilterCount>0&&<span className="facet-count">{activeFilterCount}</span>}
            </Button>}
            <Tooltip>
              <TooltipTrigger asChild>
                <Button type="button" variant="outline" size="icon-sm" className="library-refresh-btn"
                  aria-label={refreshLabel} onClick={refresh} disabled={refreshing}>
                  <RefreshCwIcon className={refreshing?'animate-spin':undefined} aria-hidden/>
                </Button>
              </TooltipTrigger>
              <TooltipContent side="bottom">{refreshLabel}</TooltipContent>
            </Tooltip>
          </div>
        </div>
        {showFilters&&<div id={filtersId} className="facet-rows">
          <div className="facet-rows-body">
            <FacetRow label={t('library.theme')} facets={themes} value={theme} onChange={setTheme} total={found.filter(byMotion).length}
              counts={count(found.filter(byMotion),entry=>[themeOf(entry.id)])}/>
            {!!motions.length&&<FacetRow label={t('library.motion')} facets={motions} value={motion} onChange={setMotion}
              total={found.filter(byTheme).length} counts={count(found.filter(byTheme),entry=>placementOf(facets,entry.id).motion)}/>}
          </div>
          {activeFilterCount>0&&<Button type="button" variant="ghost" size="sm" className="facet-clear-btn" onClick={clearFilters}>
            <XIcon aria-hidden/>{t('library.resetFilters')}
          </Button>}
        </div>}
        <TabsContent value="official">
          {!entries.length?(offline||<div className="library-empty" role="status"><p>{t('library.onlineEmpty')}</p></div>):<>
            {offline}
            {!shown.length?<div className="library-empty" role="status"><p>{t('library.noMatch')}</p>
              <Button variant="outline" size="sm" onClick={clearAll}>{t('library.clearFilters')}</Button>
            </div>:filtered||!facets?<div className="preset-gallery">{shown.map(card)}</div>:
              themes.map(row=>{
                const rows=shown.filter(entry=>themeOf(entry.id)===row.id);
                return !!rows.length&&<section className="library-shelf" key={row.id} aria-label={row.name[locale]}>
                  <h3>{row.name[locale]}<span className="facet-count">{rows.length}</span></h3>
                  <div className="preset-gallery">{rows.map(card)}</div>
                </section>;
              })}
          </>}
        </TabsContent>
        <TabsContent value="mine">
          <MyCases cases={mine} search={search} busy={busy} onOpen={cases.open} onRename={cases.rename} onRemove={cases.remove}
            onImport={()=>void cases.import().then(done=>{if(done)setTab('mine');})}/>
        </TabsContent>
      </Tabs>
    </section>
  </TooltipProvider>;
}

/** Keep the open project as one of the user's cases, or update one saved from it before. */
export function SaveCaseDialog({project,state,pending,close,save,issue}:{project:Project;state?:State;pending:boolean;close:()=>void;
  save:(value:{name:string;summary:string;example:boolean;replace?:string})=>Promise<boolean>;issue?:Issue}) {
  const {t,locale}=useI18n();
  const earlier=(state?.library?.mine??[]).filter(row=>row.origin==='project'&&row.project===project.id);
  const [replace,setReplace]=useState(earlier[0]?.id??'');
  const [name,setName]=useState(earlier[0]?.name[locale]??project.name);
  const [summary,setSummary]=useState(earlier[0]?.summary[locale]??'');
  const [example,setExample]=useState(false);
  const pick=(id:string)=>{
    setReplace(id);
    const row=earlier.find(item=>item.id===id);
    setName(row?.name[locale]??project.name);
    setSummary(row?.summary[locale]??'');
  };
  const submit=async(event:FormEvent)=>{
    event.preventDefault();
    if(!pending&&await save({name,summary,example,...(replace?{replace}:{})}))close();
  };
  const progress=state?.library?.progress;
  return <Dialog open onOpenChange={open=>{if(!open&&!pending)close();}}>
    <DialogContent className="library-share" showCloseButton={!pending}>
      <DialogHeader><DialogTitle>{t('library.saveCase')}</DialogTitle><DialogDescription>{t('library.saveCaseDescription')}</DialogDescription></DialogHeader>
      <form onSubmit={event=>void submit(event)} className="import-fields">
        {!!earlier.length&&<Field label={t('library.saveAs')} need="required"><NativeSelect value={replace} disabled={pending}
          onChange={event=>pick(event.target.value)}>
          {earlier.map(row=><option key={row.id} value={row.id}>{t('library.replaceCase',{name:row.name[locale]})}</option>)}
          <option value="">{t('library.newCase')}</option>
        </NativeSelect></Field>}
        <Field label={t('library.caseName')} need="required"><Input value={name} required maxLength={120} disabled={pending}
          onChange={event=>setName(event.target.value)}/></Field>
        <Field label={t('library.field.summary')} need="optional"><Input value={summary} maxLength={360} disabled={pending}
          onChange={event=>setSummary(event.target.value)}/></Field>
        <div>
          <Label className="toggle"><Checkbox checked={example} disabled={pending||!project.renders.length}
            onCheckedChange={value=>setExample(value===true)}/>{t('library.withResults')}</Label>
          <small className="field-hint">{t(project.renders.length?'library.withResultsHint':'library.noResults')}</small>
        </div>
        {progress&&<ProgressLine progress={progress} onCancel={()=>void window.studio.call('library.cancel')}/>}
        {issue&&<p role="alert" className="notice">{translate(t,issue)}</p>}
        {pending&&!progress&&<p role="status">{translate(t,{key:'library.saving'})}</p>}
        <Button type="submit" disabled={pending}>{t(replace?'library.updateCase':'library.saveCase')}</Button>
      </form>
    </DialogContent>
  </Dialog>;
}

export function ShareDialog({project,state,pending,close,save,issue}:{project:Project;state?:State;pending:boolean;close:()=>void;
  save:(share:Share)=>Promise<boolean>;issue?:Issue}) {
  const {t}=useI18n();
  const [share,setShare]=useState<Share>(()=>({name:project.name,summary:'',author:'',license:'',
    id:project.library_origin?.id??('project-'+project.id.slice(2,14)),revision:(project.library_origin?.revision??0)+1,
    example:project.renders.length>0,include_video:false}));
  const fields=['name','id','author','license','summary'] as const;
  const submit=async(event:FormEvent)=>{
    event.preventDefault();
    if(!pending&&await save(share))close();
  };
  const progress=state?.library?.progress;
  return <Dialog open onOpenChange={open=>{if(!open&&!pending)close();}}>
    <DialogContent className="library-share" showCloseButton={!pending}>
      <DialogHeader><DialogTitle>{t('library.exportTitle')}</DialogTitle><DialogDescription>{t('library.shareDescription')}</DialogDescription></DialogHeader>
      <form onSubmit={event=>void submit(event)} className="import-fields">
        {fields.map(key=><Field key={key} label={t(`library.field.${key}`)} need={key==='summary'?'optional':'required'}
          hint={key==='id'?t('library.idHint'):undefined}><Input value={share[key]} disabled={pending}
          required={key!=='summary'} maxLength={key==='summary'?360:key==='id'?64:120}
          pattern={key==='id'?'[a-z0-9][a-z0-9\\-]{0,63}':undefined}
          onChange={event=>setShare({...share,[key]:event.target.value})}/></Field>)}
        <Field label={t('library.field.revision')} need="required" hint={t('library.revisionHint')}><Input type="number" min={1}
          max={1000000} required disabled={pending}
          value={share.revision||''} onChange={event=>setShare({...share,revision:Number(event.target.value)})}/></Field>
        <Field label={t('library.field.contents')} need="required"
          hint={project.renders.length?undefined:t('library.noResults')}><NativeSelect disabled={pending}
          value={share.example?'example':'template'}
          onChange={event=>setShare({...share,example:event.target.value==='example'})}>
          <option value="template">{t('library.templateOnly')}</option>
          <option value="example" disabled={!project.renders.length}>{t('library.withExample')}</option>
        </NativeSelect></Field>
        {project.reference_motions.some(row=>row.clip)&&<div>
          {/* Source videos are often someone else's footage, so a share leaves them out unless asked. */}
          <Label className="toggle"><Checkbox checked={share.include_video} disabled={pending}
            onCheckedChange={value=>setShare({...share,include_video:value===true})}/>{t('library.includeVideo')}</Label>
          <small className="field-hint">{t('library.includeVideoHint')}</small>
        </div>}
        {progress&&<ProgressLine progress={progress} onCancel={()=>void window.studio.call('library.cancel')}/>}
        {issue&&<p role="alert" className="notice">{translate(t,issue)}</p>}
        {pending&&!progress&&<p role="status">{translate(t,{key:'library.packing'})}</p>}
        <Button type="submit" disabled={pending}>{t('library.exportShare')}</Button>
      </form>
    </DialogContent>
  </Dialog>;
}

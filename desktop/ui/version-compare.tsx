import {useEffect, useState} from 'react';
import {CheckIcon, Columns2Icon, PauseIcon, PlayIcon} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger} from '@/components/ui/dialog';
import {NativeSelect} from '@/components/ui/native-select';
import {CadenceBadge, playedFrames} from './cadence';
import {MaximizeButton, useMaximized} from './dialog-size';
import {cropNumber, takeNumber, versionDate} from './history';
import {knownMessage, useI18n, type Translator} from './i18n';
import {frameAt, useClock} from './playback';
import {frameAsset, PostBadge} from './postprocess';
import {PreviewBackgroundSwitch} from './preview-background';
import {asset, seconds, type Frame, type Project, type Render, type Source, type VersionDifferences} from './types';

type Kind='source'|'render';
const most=4;

export type CompareProps={project:Project; sources:Source[]; renders:Render[]; usedSource?:string; usedRender?:string;
  onSource:(id:string)=>void; onRender:(id:string)=>void; first:Kind};

/** Opens the versions of one motion and direction side by side; hidden while there is nothing to compare. */
export function CompareButton(props:CompareProps) {
  const {t}=useI18n();
  const [open,setOpen]=useState(false);
  if(props.sources.length<2&&props.renders.length<2)return null;
  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild><Button size="sm" variant="ghost" data-testid="compare-versions"><Columns2Icon/>{t('compare.open')}</Button></DialogTrigger>
    {open&&<CompareContent {...props}/>}
  </Dialog>;
}

function shownValue(t:Translator,key:string,value:unknown):string {
  if(key==='finishing.range'&&!value)return t('compare.allFrames');
  if(value===null||value===undefined||Array.isArray(value)&&!value.length)return t('compare.none');
  if(typeof value==='boolean')return t(value?'compare.on':'compare.off');
  if(key==='end'&&value==='start')return t('keyframes.endReturns');
  if(key==='motion_source'&&(value==='text'||value==='skeleton'||value==='video'))return t(`motionSource.${value}`);
  if(key==='background'&&value==='auto')return t('h3.colorAuto');
  if(key==='finishing.range'&&Array.isArray(value))return `${(value[0]??0)+1}–${value[1]??''}`;
  if(Array.isArray(value))return value.map(item=>item??'–').join(key==='middle'?'\n':', ');
  return typeof value==='object'?t('compare.custom'):String(value);
}

function CompareContent({project,sources,renders,usedSource,usedRender,onSource,onRender,first}:CompareProps) {
  const {t,locale}=useI18n();
  const [maximized,toggleMaximized]=useMaximized();
  const [kind,setKind]=useState<Kind>((first==='render'?renders:sources).length>1?first:first==='render'?'source':'render');
  const all:(Source|Render)[]=kind==='source'?sources:renders;
  const used=kind==='source'?usedSource:usedRender;
  const [picked,setPicked]=useState<Partial<Record<Kind,string[]>>>({});
  // The version in use and the newest others; removed versions drop out.
  const valid=picked[kind]?.filter(id=>all.some(row=>row.id===id))??[];
  const ids=valid.length>1?valid:[...all].sort((a,b)=>Number(b.id===used)-Number(a.id===used)).slice(0,2).map(row=>row.id);
  const shown=all.filter(row=>ids.includes(row.id));
  const [size,setSize]=useState(128);
  const [speed,setSpeed]=useState(1);
  const [scale,setScale]=useState<number|'fit'>('fit');
  const [play,setPlay]=useState(false);
  const [moment,setMoment]=useState(0);
  const [scroller,setScroller]=useState<HTMLDivElement|null>(null);
  const [box,setBox]=useState<[number,number]>();
  useEffect(()=>{
    if(!scroller)return;
    const watch=new ResizeObserver(()=>setBox([scroller.clientWidth,scroller.clientHeight]));
    watch.observe(scroller);
    return ()=>watch.disconnect();
  },[scroller]);
  const numbers=new Map(project.sources.map(source=>[source.id,source.version?.number]));
  const columns=shown.map(row=>{
    const render='variants' in row?row:undefined;
    const variant=render?.variants.find(v=>v.size===size)??render?.variants[0];
    const frames:Frame[]=(render?playedFrames(render,variant,false):(row as Source).frames)??[];
    const times=frames.map(frame=>seconds(frame.duration));
    return {row,render,frames,times,base:variant?.size??256,total:times.reduce((a,b)=>a+b,0),
      loop:(render?render.options.loop:(row as Source).provenance.loop)??true,
      title:render?`${takeNumber(t,{number:numbers.get(render.source)??0,created:0})} · ${cropNumber(t,render.version)}`:takeNumber(t,row.version)};
  });
  const length=Math.max(...columns.map(column=>column.total),0);
  const repeats=columns.some(column=>column.loop);
  // Everything starts over together after the longest version, so the same moment is always side by side.
  useClock(play&&length>0,speed,elapsed=>{
    if(elapsed>=length&&!repeats){setMoment(length);setPlay(false);}
    else setMoment(elapsed%length);
  },moment>=length?0:moment);
  const at=Math.min(moment,length);
  const starts=[...new Set(columns.flatMap(({times})=>times.map((_,index)=>
    Number(times.slice(0,index).reduce((a,b)=>a+b,0).toFixed(6)))))].sort((a,b)=>a-b);
  const step=(by:-1|1)=>{
    setPlay(false);
    const next=by>0?starts.find(start=>start>at+1e-6):[...starts].reverse().find(start=>start<at-1e-6);
    if(next!==undefined)setMoment(next);
  };
  const toggle=(id:string)=>{
    const next=ids.includes(id)?ids.filter(row=>row!==id):[...ids,id];
    if(next.length>=2&&next.length<=most)setPicked(current=>({...current,[kind]:next}));
  };
  const shownIds=shown.map(row=>row.id).join(',');
  const [differences,setDifferences]=useState<{key:string;value:VersionDifferences}>();
  const key=kind+':'+shownIds;
  useEffect(()=>{
    let live=true;
    const [kind,ids]=key.split(':');
    void window.studio.call<VersionDifferences>('versions.compare',{project:project.id,kind,ids:ids.split(',')}).then(reply=>{
      if(live&&reply.ok)setDifferences({key,value:reply.result});
    }).catch(()=>{});
    return ()=>{live=false;};
  },[key,project.id]);
  const found=differences?.key===key?differences.value:undefined;
  // Every column gets the same room; whole multiples keep the pixels even.
  const room=box&&Math.min((box[0]-16-12*(columns.length-1))/columns.length-2,box[1]-12);
  const zoomFor=(base:number)=>{
    if(scale!=='fit')return scale;
    const fit=room?room/base:1;
    return fit>=1?Math.floor(fit):Math.max(.25,fit);
  };
  const sizes=[...new Set(renders.flatMap(render=>render.variants.map(variant=>variant.size)))].sort((a,b)=>a-b);
  const label=(name:string)=>{
    const id=`compare.value.${name}`;
    return knownMessage(id)?t(id):name;
  };
  return <DialogContent className={'clip-dialog compare-dialog'+(maximized?' dialog-max':'')} data-testid="compare-dialog">
    <MaximizeButton maximized={maximized} toggle={toggleMaximized}/>
    <DialogHeader><DialogTitle>{t('compare.title')}</DialogTitle><DialogDescription>{t('compare.help',{max:most})}</DialogDescription></DialogHeader>
    <div className="preview-top">
      <div className="inline" role="group" aria-label={t('compare.kind')}>
        {([['source',sources],['render',renders]] as const).map(([value,rows])=><Button key={value} size="sm" variant="outline"
          aria-pressed={kind===value} disabled={rows.length<2} title={rows.length<2?t('compare.needTwo'):undefined}
          onClick={()=>{setKind(value);setPlay(false);setMoment(0);}}>{t(`compare.${value}`)} · {rows.length}</Button>)}
      </div>
      {kind==='render'&&<NativeSelect size="sm" aria-label={t('preview.size')} value={size} onChange={e=>setSize(Number(e.target.value))}>
        {sizes.map(n=><option key={n} value={n}>{t('unit.px',{size:n})}</option>)}</NativeSelect>}
      <NativeSelect size="sm" aria-label={t('board.playbackSpeed')} value={speed} onChange={e=>setSpeed(Number(e.target.value))}>
        <option value={0.25}>0.25×</option><option value={0.5}>0.5×</option><option value={1}>1×</option><option value={2}>2×</option></NativeSelect>
      <NativeSelect size="sm" aria-label={t('preview.magnification')} value={scale} onChange={e=>setScale(e.target.value==='fit'?'fit':Number(e.target.value))}>
        <option value="fit">{t('preview.fit')}</option><option value={1}>1×</option><option value={2}>2×</option><option value={4}>4×</option></NativeSelect>
      <PreviewBackgroundSwitch/>
    </div>
    {all.length>2&&<div className="compare-versions" role="group" aria-label={t('compare.choose')}>{all.map(row=>{
      const on=ids.includes(row.id), blocked=on?ids.length<=2:ids.length>=most;
      const render='variants' in row?row:undefined;
      return <Button key={row.id} size="xs" variant="outline" aria-pressed={on} disabled={blocked}
        title={blocked?t(on?'compare.needTwo':'compare.full',{max:most}):versionDate(locale,row.version)} onClick={()=>toggle(row.id)}>
        {render?`${takeNumber(t,{number:numbers.get(render.source)??0,created:0})} · ${cropNumber(t,render.version)}`:takeNumber(t,row.version)}
      </Button>;
    })}</div>}
    <div className="compare-columns" ref={setScroller} style={{gridTemplateColumns:`repeat(${columns.length},minmax(0,1fr))`}}>
      {columns.map(({row,render,frames,times,base,loop,title})=>{
        const index=frameAt(times,at,loop), frame=frames[index], zoom=zoomFor(base);
        return <figure key={row.id} data-version={row.id} data-frame={index}>
          <div className="compare-screen"><div className="checker pixel-screen" style={{width:base*zoom,height:base*zoom}}>
            {frame&&<img alt={title} src={render&&!frame.painted?frameAsset(project,frame.path):asset(project.id,frame.path)}/>}</div></div>
        </figure>;
      })}
    </div>
    <div className="compare-notes" style={{gridTemplateColumns:`repeat(${columns.length},minmax(0,1fr))`}}>
      {columns.map(({row,render,frames,times,loop,title},column)=><div key={row.id} data-notes={row.id}>
        <div className="inline spread wrap"><strong>{title}</strong>
          {row.id===used?<span className="editor-tag" data-testid="compare-used"><CheckIcon size={12}/>{t('compare.used')}</span>
            :<Button size="xs" onClick={()=>(kind==='source'?onSource:onRender)(row.id)}>{t('compare.use')}</Button>}</div>
        <small>{versionDate(locale,row.version)} · {t('compare.frame',{frame:frameAt(times,at,loop)+1,total:frames.length})}</small>
        {render&&<div className="clip-badges"><PostBadge project={project}/><CadenceBadge render={render}/></div>}
        {found&&<dl>{found.differs.map(name=><div key={name}><dt>{label(name)}</dt>
          <dd title={shownValue(t,name,found.versions[column]?.values[name])}>{shownValue(t,name,found.versions[column]?.values[name])}</dd></div>)}
        </dl>}
        {found&&!found.differs.length&&<small>{t('compare.same')}</small>}
      </div>)}
    </div>
    <div className="transport">
      <Button size="icon-sm" variant="outline" aria-label={t(play?'preview.pause':'preview.play')} onClick={()=>setPlay(!play)}>{play?<PauseIcon/>:<PlayIcon/>}</Button>
      <Button size="icon-sm" variant="ghost" aria-label={t('preview.back')} onClick={()=>step(-1)}>‹</Button>
      <Button size="icon-sm" variant="ghost" aria-label={t('preview.next')} onClick={()=>step(1)}>›</Button>
      <input aria-label={t('compare.time')} type="range" min={0} max={length||1} step={0.001} value={at}
        onChange={e=>{setPlay(false);setMoment(Number(e.target.value));}}/>
      <output>{at.toFixed(2)} / {length.toFixed(2)} s</output>
    </div>
  </DialogContent>;
}

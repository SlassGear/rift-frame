import {useEffect, useState} from 'react';
import {ArrowDownIcon, ArrowUpIcon, FilmIcon, ImagePlusIcon, PlusIcon, Trash2Icon} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Dialog, DialogTrigger} from '@/components/ui/dialog';
import {Input} from '@/components/ui/input';
import {NativeSelect} from '@/components/ui/native-select';
import {directionImage, withKeyframes} from './action-model';
import {middleFrames} from './canvas-model';
import {EditorDialog} from './editor-dialog';
import {imageTitle, translate, useI18n} from './i18n';
import {useImageImport} from './image-check';
import {asset, type ActionNode, type CompiledPrompt, type Direction, type Image, type Invoke, type Keyframes, type Project,
  type PromptLayer} from './types';

const none:Keyframes={middle:[],end:''};
const maxMiddle=8;
/** H3 works at 24 frames per second, whatever rate the finished clip plays at. */
const nativeFps=24;

type Slot={key:string; name:string; image?:Image; frame?:number};

function slots(node:ActionNode,project:Project,direction:Direction,t:ReturnType<typeof useI18n>['t']):Slot[] {
  const find=(id?:string)=>id?project.images.find(image=>image.id===id):undefined;
  const {middle,end}=node.keyframes??none;
  const start=find(node.view_id)??directionImage(project,direction);
  const at=middleFrames(middle,node.common.frames);
  // With no end picture the clip may still return to the start picture.
  return [{key:'start',name:t('keyframes.start'),image:start,frame:0},
    ...middle.map((row,index)=>({key:'middle-'+index,name:t('keyframes.middleNumber',{number:index+1}),image:find(row.image),frame:at[index]})),
    {key:'end',name:t(end?'keyframes.end':node.common.anchor_end&&!node.motion_source?'keyframes.endReturns':'keyframes.endFree'),
      image:end?find(end):node.common.anchor_end?start:undefined,frame:node.common.frames-1}];
}

/** The start, middle and end pictures of a special motion, on its card. The dialog behind it edits them. */
export function KeyframeStrip({node,project,direction,global,onChange,run,open,onOpen}:{node:ActionNode;project:Project;
  direction:Direction;global:PromptLayer;onChange:(edit:(node:ActionNode)=>ActionNode)=>void;run:Invoke;open:boolean;onOpen:(open:boolean)=>void}) {
  const {t}=useI18n();
  const rows=slots(node,project,direction,t);
  const chosen=!!node.view_id||!!node.keyframes;
  return <div className="keyframe-strip" data-testid="keyframe-strip">
    <div className="keyframe-cells">{rows.map(row=>{
      const reused=row.key==='end'&&!node.keyframes?.end;
      return <button key={row.key} type="button" className="keyframe-cell" data-slot={row.key} data-reused={reused||undefined}
        title={row.image?`${row.name} · ${imageTitle(t,row.image)}`:row.name} onClick={()=>onOpen(true)}>
        <span className="checker">{row.image?<img src={asset(project.id,row.image.path)} alt=""/>:<ImagePlusIcon/>}</span>
        <small>{row.name}</small>
      </button>;
    })}</div>
    <Dialog open={open} onOpenChange={onOpen}>
      <DialogTrigger asChild><Button size="sm" variant="outline"><FilmIcon/>{t(chosen?'keyframes.edit':'keyframes.add')}</Button></DialogTrigger>
      <EditorDialog title={t('keyframes.title')} description={t('keyframes.help')}>
        <KeyframeEditor node={node} project={project} direction={direction} global={global} onChange={onChange} run={run}/>
      </EditorDialog>
    </Dialog>
  </div>;
}

function KeyframeEditor({node,project,direction,global,onChange,run}:{node:ActionNode;project:Project;direction:Direction;
  global:PromptLayer;onChange:(edit:(node:ActionNode)=>ActionNode)=>void;run:Invoke}) {
  const {t}=useI18n();
  const {pick,dialog}=useImageImport(run);
  const value=node.keyframes??none;
  const originals=project.images.filter(image=>image.provenance.provider!=='approved-master');
  const master=directionImage(project,direction);
  const rows=slots(node,project,direction,t);
  const edit=(change:(value:Keyframes)=>Keyframes)=>onChange(row=>withKeyframes(row,change(row.keyframes??none)));
  const setStart=(id:string)=>onChange(row=>({...row,view_id:id}));
  const setEnd=(id:string)=>edit(row=>({...row,end:id}));
  const setMiddle=(index:number,patch:Partial<Keyframes['middle'][number]>)=>
    edit(row=>({...row,middle:row.middle.map((item,place)=>place===index?{...item,...patch}:item)}));
  const move=(index:number,by:-1|1)=>edit(row=>{
    // The pictures change places; the moments stay where they are.
    const middle=row.middle.map(item=>({...item}));
    [middle[index].image,middle[index+by].image]=[middle[index+by].image,middle[index].image];
    return {...row,middle};
  });
  const choose=async(done:(id:string)=>void,role='keyframe')=>{
    const reply=await pick({role}) as {image?:string}|undefined;
    if(reply?.image)done(reply.image);
  };
  const params=JSON.stringify({project:project.id,action:{...node,directions:[direction]},direction,global_prompt:global});
  const [preview,setPreview]=useState<{params:string;value:CompiledPrompt}>();
  useEffect(()=>{
    let live=true;
    const timer=window.setTimeout(()=>void window.studio.call<CompiledPrompt>('h3.previewPrompt',JSON.parse(params)).then(reply=>{
      if(live)setPreview({params,value:reply.ok?reply.result:{parts:{},issue:reply.issue}});
    }).catch(()=>{}),240);
    return ()=>{live=false;clearTimeout(timer);};
  },[params]);
  const shown=preview?.params===params?preview.value:undefined;
  const framing=(frame?:number)=>{
    const rule=shown?.keyframes?.pictures.find(row=>row.frame===frame)?.framing;
    return rule&&t(`keyframes.framing.${rule}`);
  };
  const select=(label:string,current:string,change:(id:string)=>void,empty?:string)=><div className="motion-ref-controls">
    <NativeSelect aria-label={label} value={current} onChange={event=>change(event.target.value)}>
      {empty!==undefined&&<option value="">{empty}</option>}
      {originals.map(image=><option key={image.id} value={image.id}>{imageTitle(t,image)}</option>)}
    </NativeSelect>
    <Button variant="outline" size="icon" aria-label={t('keyframes.import',{name:label})} title={t('keyframes.import',{name:label})}
      onClick={()=>void choose(change,empty===undefined?'keyframe':'motion-reference')}><ImagePlusIcon/></Button>
  </div>;
  const moment=(frame:number)=>t('keyframes.moment',{frame:frame+1,seconds:(frame/nativeFps).toFixed(2)});
  const row=(slot:Slot,controls:React.ReactNode,note?:string,actions?:React.ReactNode)=><li key={slot.key} className="keyframe-row" data-slot={slot.key}>
    <span className="keyframe-thumb checker">{slot.image&&<img src={asset(project.id,slot.image.path)} alt=""/>}</span>
    <div className="keyframe-fields">
      <div className="inline spread"><strong>{slot.name}</strong><small className="mono">{moment(slot.frame!)}</small></div>
      {controls}
      {note&&<small className="field-hint">{note}</small>}
    </div>
    <div className="keyframe-actions">{actions}</div>
  </li>;
  const icon=(label:string,Icon:typeof ArrowUpIcon,act:()=>void,disabled=false)=><Button size="icon-sm" variant="ghost" aria-label={label}
    title={label} disabled={disabled} onClick={act}><Icon/></Button>;
  const start=rows[0], end=rows[rows.length-1];
  return <div className="editor-settings" data-testid="keyframe-editor">
    {dialog}
    <ol className="keyframe-rows">
      {row(start,select(t('keyframes.start'),node.view_id,setStart,master?t('action.inheritReference'):t('keyframes.choose')),
        master||node.view_id?undefined:t('keyframes.startAlone',{direction}))}
      {value.middle.map((item,index)=>{
        const slot=rows[index+1];
        return row(slot,<>
          {select(slot.name,item.image,id=>setMiddle(index,{image:id}))}
          <label className="keyframe-at">{t('keyframes.at')}
            <Input type="number" min={1} max={99} step={1} placeholder={t('keyframes.even')} value={item.at??''}
              onChange={event=>{
                const at=event.target.valueAsNumber;
                setMiddle(index,{at:Number.isFinite(at)?Math.min(99,Math.max(1,Math.round(at))):null});
              }}/> %</label></>,framing(slot.frame),<>
          {icon(t('keyframes.earlier',{name:slot.name}),ArrowUpIcon,()=>move(index,-1),index===0)}
          {icon(t('keyframes.later',{name:slot.name}),ArrowDownIcon,()=>move(index,1),index===value.middle.length-1)}
          {icon(t('keyframes.remove',{name:slot.name}),Trash2Icon,()=>edit(current=>({...current,middle:current.middle.filter((_,place)=>place!==index)})))}
        </>);
      })}
      {row(end,value.end?select(t('keyframes.end'),value.end,setEnd):<small>{t(node.common.anchor_end?'keyframes.returnsHelp':'keyframes.freeHelp')}</small>,
        value.end?framing(end.frame):undefined,value.end?icon(t('keyframes.remove',{name:t('keyframes.end')}),Trash2Icon,()=>setEnd('')):undefined)}
    </ol>
    <div className="inline wrap">
      <Button size="sm" variant="outline" disabled={value.middle.length>=maxMiddle||!!node.motion_source}
        onClick={()=>void choose(image=>edit(current=>({...current,middle:[...current.middle,{image,at:null}]})))}>
        <PlusIcon/>{t('keyframes.addMiddle')}</Button>
      {!value.end&&<Button size="sm" variant="outline" disabled={!!node.motion_source} onClick={()=>void choose(setEnd)}>
        <PlusIcon/>{t('keyframes.addEnd')}</Button>}
    </div>
    {node.motion_source&&<p className="blocked-hint">{t('keyframes.motionSource')}</p>}
    {!!shown?.keyframes?.figure_height&&<small className="field-hint">{t('keyframes.height',{height:shown.keyframes.figure_height})}</small>}
    {shown?.issue&&(node.view_id||node.keyframes)&&<p className="blocked-hint" role="status" data-testid="keyframe-issue">{translate(t,shown.issue)}</p>}
    <small className="field-hint">{t('keyframes.sizeHelp')}</small>
  </div>;
}

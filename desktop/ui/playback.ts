import {useEffect, useRef} from 'react';

/** The frame shown at a moment, in seconds; a clip that does not repeat holds its last one.
 *  contact_sheet.frame_at does the same on the command line. */
export function frameAt(times:number[],moment:number,loop:boolean) {
  const total=times.reduce((a,b)=>a+b,0);
  if(moment>=total){
    if(!loop||!total)return Math.max(0,times.length-1);
    moment%=total;
  }
  let index=0;
  while(index<times.length-1&&moment-times[index]>=-1e-9)moment-=times[index++];
  return index;
}

/** Reports the seconds played since `running` began or `from` was set, on every screen refresh. */
export function useClock(running:boolean,speed:number,tick:(elapsed:number)=>void,from=0) {
  const latest=useRef(tick), start=useRef(from);
  latest.current=tick;
  start.current=from;
  useEffect(()=>{
    if(!running)return;
    const base=start.current;
    let id=0, began:number|undefined;
    const step=(now:number)=>{
      began??=now;
      id=requestAnimationFrame(step);
      latest.current(base+(now-began)/1000*speed);
    };
    id=requestAnimationFrame(step);
    return ()=>cancelAnimationFrame(id);
  },[running,speed]);
}

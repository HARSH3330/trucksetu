import {useId,useState} from 'react'
import ChoiceGroup from './ChoiceGroup'
import {dayOptions,deliverOptions,describeTimes,firstPickupDate,openTimes,pickTimes,pickupDate,pickupTimeProblem,slotOptions,syncTimes,todayOf,toExact,toSimple,typeExact,windowText,type PickupChoice,type Times} from '../lib/pickup-times'

type Props=Times&{flexible:boolean;panVerified:boolean;onChange:(patch:Partial<Times>&{flexible?:boolean})=>void;now?:Date}
const EXACT=[['start','Earliest pickup — local time'],['end','Latest pickup — local time'],['deadline','Delivery deadline — local time']] as const

/** Pickup and delivery times from three plain questions, or typed exactly. The form keeps the times; this keeps only which answers are selected. */
export default function PickupTimes({start,end,deadline,flexible,panVerified,onChange,now}:Props){
  const values={start,end,deadline},clock=()=>now??new Date(),current=clock(),problemId=useId()
  const [state,setState]=useState(()=>openTimes(values,current))
  const live=syncTimes(state,values,current),{exact,choice}=live
  const pick=(patch:Partial<PickupChoice>)=>{const at=clock(),next=pickTimes(syncTimes(state,values,at),patch,at);setState(next.state);onChange(next.times)}
  const type=(patch:Partial<Times>)=>{setState(typeExact(live,values,patch));onChange(patch)}
  const problem=pickupTimeProblem(start,current),day=pickupDate(choice,current)
  const complete=Boolean(choice.day&&choice.slot&&choice.deliver)
  const sentence=exact||problem||!complete?'':describeTimes(values)
  const forToday=(exact?start.slice(0,10):day)===todayOf(current)
  const kept=!exact&&!problem&&!choice.day&&!choice.slot&&!choice.deliver&&Boolean(start||end||deadline)
  // An answer already given stays selectable; the form still holds the window it stands for.
  const days=dayOptions(current).map(option=>option.value===choice.day?{...option,disabled:false}:option)
  const slots=slotOptions(day,current).map(option=>option.value===choice.slot&&day&&start&&end?{...option,disabled:false,hint:windowText(start,end)}:option)
  return <>
    {exact?<div className="demand-fields">{EXACT.map(([key,label])=><label key={key}>{label}<input required type="datetime-local" value={values[key]} aria-invalid={key==='start'&&Boolean(problem)} aria-describedby={key==='start'&&problem?problemId:undefined} onChange={event=>type({[key]:event.target.value})}/></label>)}</div>
    :<>
      <ChoiceGroup legend="Pickup day" options={days} value={choice.day} onChange={value=>pick({day:value as PickupChoice['day']})}/>
      {choice.day==='date'&&<div className="demand-fields"><label>Pickup date<input required type="date" min={firstPickupDate(current)} value={choice.date} onChange={event=>pick({date:event.target.value})}/></label></div>}
      <ChoiceGroup legend="Pickup time" options={slots} value={choice.slot} onChange={value=>pick({slot:value as PickupChoice['slot']})}/>
      <ChoiceGroup legend="Deliver by" options={deliverOptions(day)} value={choice.deliver} onChange={value=>pick({deliver:value as PickupChoice['deliver']})}/>
      {choice.deliver==='date'&&<div className="demand-fields"><label>Delivery date<input required type="date" min={day||firstPickupDate(current)} value={choice.deliverDate} onChange={event=>pick({deliverDate:event.target.value})}/></label></div>}
    </>}
    <label className="demand-check"><input type="checkbox" checked={flexible} onChange={event=>onChange({flexible:event.target.checked})}/>My pickup timing is flexible within this window</label>
    {problem&&<p id={problemId} role="alert" className="format-hint format-warning">{problem}</p>}
    <div role="status" className={sentence||forToday||kept?'demand-note':undefined}>
      {sentence&&<p>{sentence}</p>}
      {kept&&<p>Answer all three questions to replace your exact times, or choose Set exact times to keep them.</p>}
      {forToday&&<p>Truck owners have little time to bid.</p>}
      {forToday&&!panVerified&&<p>PAN is checked by a person, so today's pickup may not be possible.</p>}
    </div>
    <button type="button" className="secondary" onClick={()=>setState(exact?toSimple(values,clock()):toExact(live))}>{exact?'Use simple choices':'Set exact times'}</button>
  </>
}

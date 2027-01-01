import {localInput} from './bid-defaults'

/** Every value is a browser-local "YYYY-MM-DDTHH:mm" string, as datetime-local inputs use, or '' when not decided. */
export type Times={start:string;end:string;deadline:string}
export type PickupChoice={day:''|'today'|'tomorrow'|'date';date:string;slot:''|'morning'|'afternoon'|'evening'|'any';deliver:''|'same'|'next'|'three'|'date';deliverDate:string}
type Option={value:string;label:string;hint?:string;disabled?:boolean}

export const blankChoice:PickupChoice={day:'',date:'',slot:'',deliver:'',deliverDate:''}
const HOUR=60,NOTICE=60,MINIMUM=30
/** Minutes after midnight. "any" stays last, so a shortened evening is read back as Evening. */
const SLOTS=[
  {value:'morning',label:'Morning',from:6*HOUR,to:12*HOUR},
  {value:'afternoon',label:'Afternoon',from:12*HOUR,to:17*HOUR},
  {value:'evening',label:'Evening',from:17*HOUR,to:21*HOUR},
  {value:'any',label:'Any time',from:6*HOUR,to:21*HOUR},
] as const
const DELIVERY_DAYS={same:0,next:1,three:3} as const
const DAYS=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'],MONTHS=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']

const pad=(value:number)=>String(value).padStart(2,'0')
const stamp=(day:string,minutes:number)=>`${day}T${pad(Math.floor(minutes/60))}:${pad(minutes%60)}`
const minutesOf=(value:string)=>Number(value.slice(11,13))*60+Number(value.slice(14,16))
export const todayOf=(now:Date)=>localInput(now.toISOString()).slice(0,10)

/** Calendar arithmetic on the date itself, so clock changes never shift the day. '' when the date does not exist. */
function addDays(day:string,count:number):string{
  if(!/^\d{4}-\d\d-\d\d$/.test(day))return ''
  const [year,month,date]=day.split('-').map(Number),real=new Date(Date.UTC(year,month-1,date))
  if(real.toISOString().slice(0,10)!==day)return ''
  return new Date(Date.UTC(year,month-1,date+count)).toISOString().slice(0,10)
}

function clock(minutes:number){
  const hour=Math.floor(minutes/60),rest=minutes%60
  return `${hour%12||12}${rest?':'+pad(rest):''} ${hour<12?'am':'pm'}`
}
function dayText(day:string){
  const date=new Date(day+'T00:00:00Z')
  return `${DAYS[date.getUTCDay()]} ${date.getUTCDate()} ${MONTHS[date.getUTCMonth()]}`
}

/** An hour from now, rounded up to the half hour, in minutes after today's midnight. */
function earliestToday(now:Date){
  const minutes=now.getHours()*60+now.getMinutes()+(now.getSeconds()||now.getMilliseconds()?1:0)
  return Math.ceil((minutes+NOTICE)/30)*30
}
const slotStart=(from:number,day:string,now:Date)=>day===todayOf(now)?Math.max(from,earliestToday(now)):from

/** The pickup times for a day ("YYYY-MM-DD", or '' when not chosen yet). */
export function slotOptions(day:string,now:Date):Option[]{
  return SLOTS.map(({value,label,from,to})=>{
    const start=slotStart(from,day,now),disabled=to-start<HOUR
    return {value,label,disabled,hint:disabled?'Too little time left today':`${clock(start)}–${clock(to)}`}
  })
}
const slotOpen=(slot:string,day:string,now:Date)=>slotOptions(day,now).some(option=>option.value===slot&&!option.disabled)
const todayOpen=(now:Date)=>slotOptions(todayOf(now),now).some(option=>!option.disabled)

export function dayOptions(now:Date):Option[]{
  const today=todayOf(now),open=todayOpen(now)
  return [
    {value:'today',label:'Today',disabled:!open,hint:open?dayText(today):'No pickup time left today'},
    {value:'tomorrow',label:'Tomorrow',hint:dayText(addDays(today,1))},
    {value:'date',label:'Pick a date'},
  ]
}
/** The first day the date box may offer. */
export const firstPickupDate=(now:Date)=>todayOpen(now)?todayOf(now):addDays(todayOf(now),1)

export function deliverOptions(pickupDay:string):Option[]{
  const hint=(days:number,before='')=>pickupDay?before+dayText(addDays(pickupDay,days)):undefined
  return [
    {value:'same',label:'Same day',hint:hint(0)},
    {value:'next',label:'Next day',hint:hint(1)},
    {value:'three',label:'Within 3 days',hint:hint(3,'By ')},
    {value:'date',label:'Pick a date'},
  ]
}

/** The chosen pickup day as "YYYY-MM-DD"; '' when missing, not a real date or already over. */
export function pickupDate(choice:PickupChoice,now:Date):string{
  const today=todayOf(now)
  if(choice.day==='today')return today
  if(choice.day==='tomorrow')return addDays(today,1)
  const picked=choice.day==='date'?addDays(choice.date,0):''
  return picked>=today?picked:''
}

const deadlineOn=(day:string,pickupDay:string,windowEnd:number)=>stamp(day,day===pickupDay&&windowEnd===21*HOUR?23*HOUR:21*HOUR)

/** A deadline is given only with a pickup window, because alone it could not be read back. */
export function buildTimes(choice:PickupChoice,now:Date):Times{
  const day=pickupDate(choice,now),slot=SLOTS.find(item=>item.value===choice.slot)
  if(!day||!slot||!slotOpen(slot.value,day,now))return {start:'',end:'',deadline:''}
  const delivery=!choice.deliver?'':choice.deliver==='date'?addDays(choice.deliverDate,0):addDays(day,DELIVERY_DAYS[choice.deliver])
  return {start:stamp(day,slotStart(slot.from,day,now)),end:stamp(day,slot.to),deadline:delivery&&delivery>=day?deadlineOn(delivery,day,slot.to):''}
}

/** The choices behind stored times, or 'exact' when they fit none. A pickup day that is over comes back with no day, so the form asks for a new one. */
export function readChoice({start,end,deadline}:Times,now:Date):PickupChoice|'exact'{
  if(!start&&!end&&!deadline)return blankChoice
  const day=addDays(start.slice(0,10),0),today=todayOf(now),from=minutesOf(start)
  if(!day||end.slice(0,10)!==day)return 'exact'
  // Today's start was moved to fit an earlier clock, so any half hour up to what we would offer now is one of ours.
  const moved=(slot:typeof SLOTS[number])=>day<=today&&from%30===0&&from>slot.from&&slot.to-from>=HOUR&&(day<today||from<=earliestToday(now))
  const slot=SLOTS.find(item=>end===stamp(day,item.to)&&(from===item.from||moved(item)))
  if(!slot)return 'exact'
  const read:PickupChoice={...blankChoice,slot:slot.value,...(day<today?{}:day===today?{day:'today'}:day===addDays(today,1)?{day:'tomorrow'}:{day:'date',date:day})}
  if(!deadline)return read
  const delivery=addDays(deadline.slice(0,10),0)
  if(!delivery||delivery<day||deadline!==deadlineOn(delivery,day,slot.to))return 'exact'
  const preset=(['same','next','three'] as const).find(key=>addDays(day,DELIVERY_DAYS[key])===delivery)
  return {...read,...(preset?{deliver:preset}:{deliver:'date',deliverDate:delivery})}
}

export const windowText=(start:string,end:string)=>start.slice(0,10)===end.slice(0,10)
  ?`${clock(minutesOf(start))}–${clock(minutesOf(end))}`
  :`${clock(minutesOf(start))} – ${dayText(end.slice(0,10))}, ${clock(minutesOf(end))}`

/** "Pickup Tue 29 Dec, 6 am–12 pm. Deliver by Wed 30 Dec, 9 pm."; '' while anything is missing. */
export function describeTimes({start,end,deadline}:Times):string{
  if(!start||!end||!deadline)return ''
  return `Pickup ${dayText(start.slice(0,10))}, ${windowText(start,end)}. Deliver by ${dayText(deadline.slice(0,10))}, ${clock(minutesOf(deadline))}.`
}

/** The server refuses a pickup under 30 minutes away; say so before publishing. */
export function pickupTimeProblem(start:string,now:Date):string|null{
  const time=start?new Date(start).getTime():NaN
  if(!Number.isFinite(time)||time-now.getTime()>=MINIMUM*60000)return null
  return time<=now.getTime()?'This pickup time has passed. Choose a new pickup day or time.':'Pickup must be at least 30 minutes from now. Choose a later day or time.'
}

/** What the questions show. `made` is what the form held after our last change and `on` the day it was made, so outside changes and midnight are noticed. */
export type TimesState={exact:boolean;choice:PickupChoice;made:Times;on:string}

/** Once the stored pickup is too close, unselect today's answers so that every option, even the same one, can be tapped again. */
function settle(state:TimesState,now:Date):TimesState{
  const {choice}=state
  if(state.exact||!pickupTimeProblem(state.made.start,now)||pickupDate(choice,now)!==todayOf(now))return state
  return {...state,choice:{...choice,slot:'',...(todayOpen(now)?{}:{day:'' as const})}}
}

export function openTimes(values:Times,now:Date):TimesState{
  const read=readChoice(values,now)
  return settle({exact:read==='exact',choice:read==='exact'?blankChoice:read,made:values,on:todayOf(now)},now)
}

/** The state to show for the form's current values; never changes those values. */
export function syncTimes(state:TimesState,values:Times,now:Date):TimesState{
  if(state.exact)return state
  const {made,choice}=state
  const replaced=made.start!==values.start||made.end!==values.end||made.deadline!==values.deadline
  const midnight=state.on!==todayOf(now)&&values.start!==''&&(choice.day==='today'||choice.day==='tomorrow')
  return replaced||midnight?openTimes(values,now):settle(state,now)
}

/** Applies one answer. A pickup time the new day no longer allows is cleared. */
export function pickTimes(state:TimesState,patch:Partial<PickupChoice>,now:Date):{state:TimesState;times:Times}{
  const choice={...state.choice,...patch},day=pickupDate(choice,now)
  if(choice.slot&&!slotOpen(choice.slot,day,now))choice.slot=''
  const times=buildTimes(choice,now)
  return {state:{exact:false,choice,made:times,on:todayOf(now)},times}
}

export const toExact=(state:TimesState):TimesState=>({...state,exact:true})
export const typeExact=(state:TimesState,values:Times,patch:Partial<Times>):TimesState=>({...state,exact:true,made:{...values,...patch}})
/** Back to the questions. Times that fit no choice stay in the form until something new is picked. */
export const toSimple=(values:Times,now:Date):TimesState=>({...openTimes(values,now),exact:false})

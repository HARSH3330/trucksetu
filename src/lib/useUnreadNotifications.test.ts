import {describe,expect,it,vi} from 'vitest'
import {ApiError} from './api'
import {BASE_INTERVAL_MS,MAX_INTERVAL_MS,NOTIFICATIONS_CHANGED,badgeText,bellLabel,createUnreadPoller,notifyNotificationsChanged} from './useUnreadNotifications'

function harness(options:{visible?:boolean;results?:Array<number|Error>}={}){
  let visible=options.visible??true
  const results=[...(options.results??[])]
  const timers:{fn:()=>void;ms:number;id:number}[]=[]
  let nextId=1
  const counts:number[]=[]
  const fetchCount=vi.fn(async()=>{const next=results.shift();if(next instanceof Error)throw next;return next??0})
  const poller=createUnreadPoller({
    fetchCount,
    isVisible:()=>visible,
    schedule:(fn,ms)=>{const id=nextId++;timers.push({fn,ms,id});return id},
    cancel:id=>{const index=timers.findIndex(timer=>timer.id===id);if(index>=0)timers.splice(index,1)},
    onCount:count=>counts.push(count),
    isUnauthorized:error=>error instanceof ApiError&&error.status===401,
  })
  return {poller,fetchCount,timers,counts,setVisible:(value:boolean)=>{visible=value},
    async fire(){const timer=timers.shift();if(!timer)throw new Error('no timer scheduled');timer.fn();await flush()}}
}
const flush=()=>new Promise(resolve=>setTimeout(resolve,0))

describe('unread notification poller',()=>{
  it('fetches immediately and then every 60 seconds while visible',async()=>{
    const h=harness({results:[3,4]})
    await h.poller.refresh()
    expect(h.counts).toEqual([3])
    expect(h.timers.map(timer=>timer.ms)).toEqual([BASE_INTERVAL_MS])
    expect(BASE_INTERVAL_MS).toBe(60_000)
    await h.fire()
    expect(h.counts).toEqual([3,4])
    expect(h.timers).toHaveLength(1)
  })

  it('does not fetch or reschedule while the tab is hidden, and resumes on refresh',async()=>{
    const h=harness({results:[1,2]})
    await h.poller.refresh()
    h.setVisible(false)
    await h.fire()
    expect(h.fetchCount).toHaveBeenCalledTimes(1)
    expect(h.timers).toHaveLength(0)
    h.setVisible(true)
    await h.poller.refresh()
    expect(h.counts).toEqual([1,2])
    expect(h.timers).toHaveLength(1)
  })

  it('keeps the last count on errors and doubles the interval up to five minutes',async()=>{
    const h=harness({results:[5,new Error('offline'),new Error('offline'),new Error('offline'),new Error('offline'),new Error('offline'),7]})
    await h.poller.refresh()
    const intervals:number[]=[]
    for(let i=0;i<6;i++){intervals.push(h.timers[0].ms);await h.fire()}
    expect(intervals).toEqual([60_000,120_000,240_000,MAX_INTERVAL_MS,MAX_INTERVAL_MS,MAX_INTERVAL_MS])
    expect(MAX_INTERVAL_MS).toBe(300_000)
    expect(h.counts).toEqual([5,7])
    expect(h.timers[0].ms).toBe(BASE_INTERVAL_MS)
  })

  it('stops polling and clears the count when the session is signed out',async()=>{
    const h=harness({results:[2,new ApiError(401,'Sign in')]})
    await h.poller.refresh()
    await h.fire()
    expect(h.counts).toEqual([2,0])
    expect(h.timers).toHaveLength(0)
    await h.poller.refresh()
    expect(h.fetchCount).toHaveBeenCalledTimes(2)
  })

  it('a manual refresh replaces the pending timer instead of adding another',async()=>{
    const h=harness({results:[1,2]})
    await h.poller.refresh()
    await h.poller.refresh()
    expect(h.timers).toHaveLength(1)
    expect(h.counts).toEqual([1,2])
  })

  it('stop cancels the timer and ignores late results',async()=>{
    let resolve:(value:number)=>void=()=>{}
    const h=harness()
    h.fetchCount.mockImplementationOnce(()=>new Promise<number>(r=>{resolve=r}))
    const pending=h.poller.refresh()
    h.poller.stop()
    resolve(9)
    await pending
    expect(h.counts).toEqual([])
    expect(h.timers).toHaveLength(0)
  })

  it('rejects malformed counts as errors',async()=>{
    const h=harness({results:[-1]})
    await h.poller.refresh()
    expect(h.counts).toEqual([])
    expect(h.timers[0].ms).toBe(120_000)
  })
})

describe('bell badge text',()=>{
  it('caps the visible number at 99+',()=>{
    expect(badgeText(0)).toBe('')
    expect(badgeText(7)).toBe('7')
    expect(badgeText(99)).toBe('99')
    expect(badgeText(100)).toBe('99+')
  })
  it('announces the unread count in the accessible name',()=>{
    expect(bellLabel(0)).toBe('Messages and notifications')
    expect(bellLabel(1)).toBe('Messages and notifications, 1 unread')
    expect(bellLabel(250)).toBe('Messages and notifications, 99+ unread')
  })
  it('dispatches a change event so open screens can refresh the badge',()=>{
    const dispatchEvent=vi.fn()
    vi.stubGlobal('window',{dispatchEvent})
    notifyNotificationsChanged()
    expect(dispatchEvent).toHaveBeenCalledWith(expect.objectContaining({type:NOTIFICATIONS_CHANGED}))
    vi.unstubAllGlobals()
  })
})

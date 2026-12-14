import {useCallback,useEffect,useRef,useState} from 'react'
import {ApiError,apiFetch,type NotificationUnreadCount} from './api'

export const BASE_INTERVAL_MS=60_000
export const MAX_INTERVAL_MS=300_000
export const NOTIFICATIONS_CHANGED='transivox:notifications-changed'
const BELL_NAME='Messages and notifications'

/** Tell the header badge to re-check the unread count, e.g. after items were marked read. */
export function notifyNotificationsChanged(){window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED))}

export function badgeText(count:number):string{return count<=0?'':count>99?'99+':String(count)}
export function bellLabel(count:number):string{return count>0?`${BELL_NAME}, ${badgeText(count)} unread`:BELL_NAME}

type TimerId=unknown
export type UnreadPollerDeps={
  fetchCount:()=>Promise<number>
  isVisible:()=>boolean
  schedule:(fn:()=>void,ms:number)=>TimerId
  cancel:(id:TimerId)=>void
  onCount:(count:number)=>void
  isUnauthorized:(error:unknown)=>boolean
}

/**
 * Polls the unread count while the page is visible. Errors keep the last count and back off
 * (doubling up to MAX_INTERVAL_MS); a signed-out response clears the count and stops for good.
 */
export function createUnreadPoller(deps:UnreadPollerDeps){
  let interval=BASE_INTERVAL_MS
  let timer:TimerId|null=null
  let stopped=false
  let inFlight=false
  let again=false

  function clearTimer(){if(timer!==null){deps.cancel(timer);timer=null}}
  async function refresh():Promise<void>{
    if(stopped)return
    clearTimer()
    if(!deps.isVisible())return
    if(inFlight){again=true;return}
    inFlight=true
    try{
      const count=await deps.fetchCount()
      if(stopped)return
      if(!Number.isInteger(count)||count<0)throw new Error('Invalid unread count')
      interval=BASE_INTERVAL_MS
      deps.onCount(count)
    }catch(error){
      if(stopped)return
      if(deps.isUnauthorized(error)){stop();deps.onCount(0);return}
      interval=Math.min(interval*2,MAX_INTERVAL_MS)
    }finally{inFlight=false}
    if(stopped)return
    if(again){again=false;return refresh()}
    if(deps.isVisible())timer=deps.schedule(()=>{timer=null;void refresh()},interval)
  }
  function stop(){stopped=true;clearTimer()}
  return {refresh,stop}
}

export function useUnreadNotifications(enabled:boolean):{count:number;refresh:()=>void}{
  const [count,setCount]=useState(0)
  const poller=useRef<ReturnType<typeof createUnreadPoller>|null>(null)
  useEffect(()=>{
    setCount(0)
    if(!enabled)return
    const current=createUnreadPoller({
      fetchCount:()=>apiFetch<NotificationUnreadCount>('/notifications/unread-count').then(result=>result.unread_count),
      isVisible:()=>document.visibilityState==='visible',
      schedule:(fn,ms)=>window.setTimeout(fn,ms),
      cancel:id=>window.clearTimeout(id as number),
      onCount:setCount,
      isUnauthorized:error=>error instanceof ApiError&&error.status===401,
    })
    poller.current=current
    const refreshNow=()=>{void current.refresh()}
    // Returning to the tab fires both focus and visibilitychange; one check is enough.
    let lastReturn=0
    const onReturn=()=>{const now=Date.now();if(now-lastReturn<2000)return;lastReturn=now;refreshNow()}
    const onVisibility=()=>{if(document.visibilityState==='visible')onReturn()}
    window.addEventListener('focus',onReturn)
    window.addEventListener(NOTIFICATIONS_CHANGED,refreshNow)
    document.addEventListener('visibilitychange',onVisibility)
    refreshNow()
    return()=>{
      current.stop()
      if(poller.current===current)poller.current=null
      window.removeEventListener('focus',onReturn)
      window.removeEventListener(NOTIFICATIONS_CHANGED,refreshNow)
      document.removeEventListener('visibilitychange',onVisibility)
    }
  },[enabled])
  const refresh=useCallback(()=>{void poller.current?.refresh()},[])
  return {count,refresh}
}

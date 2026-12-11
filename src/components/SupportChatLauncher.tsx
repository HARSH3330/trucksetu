import {useCallback,useEffect,useRef,useState,type Ref} from 'react'
import {MessageCircle} from 'lucide-react'
import {ApiError,apiFetch,type CurrentUser} from '../lib/api'
import {OPEN_SUPPORT_EVENT,SUPPORT_CHANGED_EVENT,canUseSupportChat,loadSupportConfig,loadSupportUnreadCount,type SupportConfig} from '../lib/support'
import {badgeText,createUnreadPoller} from '../lib/useUnreadNotifications'
import SupportChatPanel from './SupportChatPanel'
import './SupportChat.css'

export function supportLauncherLabel(count:number):string{
  return count>0?`Help and support, ${badgeText(count)} unread`:'Help and support'
}

export function SupportLauncherButton({count,expanded,onClick,buttonRef}:{count:number;expanded:boolean;onClick:()=>void;buttonRef?:Ref<HTMLButtonElement>}){
  return <button ref={buttonRef} type="button" className="support-launcher" aria-label={supportLauncherLabel(count)} aria-haspopup="dialog" aria-expanded={expanded} onClick={onClick}>
    <MessageCircle aria-hidden="true"/><span>Help</span>
    {count>0&&<span className="support-launcher-badge" aria-hidden="true">{badgeText(count)}</span>}
  </button>
}

/** Same visible-tab, back-off polling as the notification bell, against the support count. */
function useSupportUnread(enabled:boolean){
  const [count,setCount]=useState(0)
  useEffect(()=>{
    setCount(0)
    if(!enabled)return
    const poller=createUnreadPoller({
      fetchCount:()=>loadSupportUnreadCount(apiFetch),
      isVisible:()=>document.visibilityState==='visible',
      schedule:(fn,ms)=>window.setTimeout(fn,ms),
      cancel:id=>window.clearTimeout(id as number),
      onCount:setCount,
      isUnauthorized:error=>error instanceof ApiError&&[401,404].includes(error.status),
    })
    const refresh=()=>{void poller.refresh()}
    const onVisibility=()=>{if(document.visibilityState==='visible')refresh()}
    window.addEventListener(SUPPORT_CHANGED_EVENT,refresh)
    document.addEventListener('visibilitychange',onVisibility)
    refresh()
    return()=>{poller.stop();window.removeEventListener(SUPPORT_CHANGED_EVENT,refresh);document.removeEventListener('visibilitychange',onVisibility)}
  },[enabled])
  return count
}

export default function SupportChatLauncher({user}:{user:CurrentUser|null}){
  const allowed=canUseSupportChat(user)
  const [config,setConfig]=useState<SupportConfig|null>(null)
  const [open,setOpen]=useState(false)
  const launcher=useRef<HTMLButtonElement>(null)
  useEffect(()=>{
    setConfig(null);setOpen(false)
    if(!allowed)return
    let cancelled=false
    void loadSupportConfig(apiFetch).then(result=>{if(!cancelled)setConfig(result)})
    return()=>{cancelled=true}
  },[allowed,user?.id])
  const count=useSupportUnread(Boolean(config))
  useEffect(()=>{
    if(!config)return
    const show=()=>setOpen(true)
    window.addEventListener(OPEN_SUPPORT_EVENT,show)
    return()=>window.removeEventListener(OPEN_SUPPORT_EVENT,show)
  },[config])
  const close=useCallback(()=>{
    setOpen(false)
    // The dialog restores focus to whatever opened it; a notification link should still land on Help.
    requestAnimationFrame(()=>launcher.current?.focus())
  },[])
  if(!allowed||!config)return null
  return <>
    <SupportLauncherButton buttonRef={launcher} count={count} expanded={open} onClick={()=>setOpen(true)}/>
    {open&&<SupportChatPanel config={config} onClose={close}/>}
  </>
}

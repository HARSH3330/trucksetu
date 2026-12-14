import {useCallback,useEffect,useRef,useState,type FormEvent,type ReactNode,type Ref} from 'react'
import {ArrowLeft,Send,ShieldAlert,X} from 'lucide-react'
import {apiFetch} from '../lib/api'
import {useDialog} from '../lib/useDialog'
import {CLOSED_MESSAGE,MESSAGE_MAX,OFFLINE_NOTE,SAFETY_NOTE,SUPPORT_TOPICS,mergeMessages,messagesPath,notifySupportChanged,postSupportMessage,sendFailure,startSupportThread,statusLabel,supportErrorText,topicLabel,type SendFailure,type SupportBooking,type SupportConfig,type SupportMessage,type SupportMessagesPage,type SupportThread,type SupportThreadList as ThreadListResponse,type SupportTopic} from '../lib/support'

export const THREAD_POLL_MS=10_000
type LoadState='loading'|'ready'|'error'
const when=(iso:string)=>new Date(iso).toLocaleString('en-IN',{day:'numeric',month:'short',hour:'numeric',minute:'2-digit'})

export function SupportPanelFrame({config,onClose,dialogRef,children}:{config:SupportConfig;onClose:()=>void;dialogRef?:Ref<HTMLDivElement>;children:ReactNode}){
  return <div className="support-overlay" onMouseDown={event=>{if(event.target===event.currentTarget)onClose()}}>
    <div ref={dialogRef} className="support-panel" role="dialog" aria-modal="true" aria-labelledby="support-panel-title" aria-describedby="support-panel-hours" tabIndex={-1}>
      <header className="support-panel-head">
        <div>
          <h2 id="support-panel-title">Help &amp; support</h2>
          <p id="support-panel-hours" className="support-hours">{config.hours}. {config.reply_promise}</p>
          {!config.online&&<p className="support-offline"><b>{OFFLINE_NOTE}.</b> Write anyway; we reply during support hours.</p>}
        </div>
        <button type="button" className="support-icon-button" aria-label="Close help and support" onClick={onClose}><X aria-hidden="true"/></button>
      </header>
      <p className="support-safety"><ShieldAlert aria-hidden="true"/><span>{SAFETY_NOTE}</span></p>
      <div className="support-panel-body">{children}</div>
    </div>
  </div>
}

export function SupportThreadList({state,threads,onOpen,onRetry,errorText}:{state:LoadState;threads:SupportThread[];onOpen:(thread:SupportThread)=>void;onRetry:()=>void;errorText?:string}){
  if(state==='loading')return <p className="support-muted" role="status">Loading your conversations…</p>
  if(state==='error')return <div className="support-error-box"><p role="alert">{errorText||'Your conversations could not be loaded.'}</p><button type="button" className="support-secondary" onClick={onRetry}>Retry</button></div>
  if(!threads.length)return <p className="support-empty">No conversations yet. Start one below.</p>
  return <ul className="support-thread-list">{threads.map(thread=><li key={thread.id}>
    <button type="button" className={`support-thread-item${thread.unread?' unread':''}`} onClick={()=>onOpen(thread)}>
      <span className="support-thread-top"><b>{thread.public_id}</b>{thread.unread&&<em className="support-unread">New reply</em>}</span>
      <small>{topicLabel(thread.topic)}{thread.booking_public_id?` · Booking ${thread.booking_public_id}`:''}</small>
      <span className="support-thread-foot"><span className={`support-status status-${thread.status}`}>{statusLabel(thread.status)}</span><time dateTime={thread.last_message_at}>{when(thread.last_message_at)}</time></span>
    </button>
  </li>)}</ul>
}

export type NewConversationDraft={topic:SupportTopic;bookingId:string;message:string}
function FailureNote({failure,onRetry}:{failure:SendFailure|null;onRetry:()=>void}){
  if(!failure)return null
  return <div className="support-error-box"><p role="alert" className="support-error">{failure.message}</p>{failure.kind==='failed'&&<button type="button" className="support-secondary" onClick={onRetry}>Retry</button>}</div>
}

export function NewSupportConversation({topic,bookingId,message,bookings,sending,failure,onChange,onSubmit,messageRef}:NewConversationDraft&{bookings:SupportBooking[];sending:boolean;failure:SendFailure|null;onChange:(patch:Partial<NewConversationDraft>)=>void;onSubmit:()=>void;messageRef?:Ref<HTMLTextAreaElement>}){
  const submit=(event:FormEvent)=>{event.preventDefault();if(!sending&&message.trim())onSubmit()}
  return <form className="support-new" onSubmit={submit} aria-labelledby="support-new-title">
    <h3 id="support-new-title">New conversation</h3>
    <fieldset className="support-topics"><legend>Topic</legend>
      {SUPPORT_TOPICS.map(([value,label])=><label key={value} className={topic===value?'selected':undefined}><input type="radio" name="support-topic" value={value} checked={topic===value} disabled={sending} onChange={()=>onChange({topic:value})}/>{label}</label>)}
    </fieldset>
    <label htmlFor="support-new-booking">Booking (optional)</label>
    <select id="support-new-booking" value={bookingId} disabled={sending} onChange={event=>onChange({bookingId:event.target.value})}>
      <option value="">No booking</option>
      {bookings.map(booking=><option key={booking.id} value={booking.id}>{booking.public_id} · {booking.pickup} to {booking.destination}</option>)}
    </select>
    <label htmlFor="support-new-message">Message</label>
    <textarea id="support-new-message" ref={messageRef} rows={4} maxLength={MESSAGE_MAX} value={message} disabled={sending} aria-describedby="support-new-count" onChange={event=>onChange({message:event.target.value})}/>
    <small id="support-new-count" className="support-count">{message.length}/{MESSAGE_MAX} characters</small>
    <FailureNote failure={failure} onRetry={onSubmit}/>
    <button type="submit" className="support-primary" disabled={sending||!message.trim()}>{sending?'Sending…':'Send'}</button>
  </form>
}

const SENDER:Record<SupportMessage['sender_role'],{className:string;label:string}>={user:{className:'mine',label:'You'},admin:{className:'support',label:'TransivoX Support'},system:{className:'notice',label:'Notice'}}

export function SupportThreadView({thread,messages,state,draft,sending,failure,onDraft,onSend,onBack,onRetryLoad,onStartNew,headingRef}:{thread:SupportThread;messages:SupportMessage[];state:LoadState;draft:string;sending:boolean;failure:SendFailure|null;onDraft:(value:string)=>void;onSend:()=>void;onBack:()=>void;onRetryLoad:()=>void;onStartNew:()=>void;headingRef?:Ref<HTMLHeadingElement>}){
  const closed=thread.status==='closed'||failure?.kind==='closed'
  const submit=(event:FormEvent)=>{event.preventDefault();if(!sending&&draft.trim())onSend()}
  return <section className="support-thread" aria-labelledby="support-thread-title">
    <button type="button" className="support-back" onClick={onBack}><ArrowLeft aria-hidden="true"/>All conversations</button>
    <div className="support-thread-head">
      <h3 id="support-thread-title" ref={headingRef} tabIndex={-1}>{thread.public_id}</h3>
      <small>{topicLabel(thread.topic)}{thread.booking_public_id?` · Booking ${thread.booking_public_id}`:''} · <span className={`support-status status-${thread.status}`}>{statusLabel(thread.status)}</span></small>
    </div>
    {state==='loading'&&<p className="support-muted" role="status">Loading messages…</p>}
    {state==='error'&&<div className="support-error-box"><p role="alert">Messages could not be loaded.</p><button type="button" className="support-secondary" onClick={onRetryLoad}>Retry</button></div>}
    {state==='ready'&&<ol className="support-messages" role="log" aria-label="Messages" aria-live="polite">{messages.map(message=>{const sender=SENDER[message.sender_role]??SENDER.system;return <li key={message.id} className={`support-msg ${sender.className}`}>
      <span className="support-msg-sender">{sender.label}</span><p>{message.body}</p><time dateTime={message.created_at}>{when(message.created_at)}</time>
    </li>})}</ol>}
    {state==='ready'&&!messages.length&&<p className="support-muted">No messages yet.</p>}
    {closed?<div className="support-closed"><p role={failure?.kind==='closed'?'alert':undefined}>{CLOSED_MESSAGE}</p><button type="button" className="support-primary" onClick={onStartNew}>Start a new conversation</button></div>
    :<form className="support-compose" onSubmit={submit}>
      {thread.status==='resolved'&&<p className="support-muted">Marked resolved. Reply within 7 days of resolution to reopen it.</p>}
      <label htmlFor="support-reply">Reply</label>
      <textarea id="support-reply" rows={3} maxLength={MESSAGE_MAX} value={draft} disabled={sending} aria-describedby="support-reply-count" onChange={event=>onDraft(event.target.value)}/>
      <small id="support-reply-count" className="support-count">{draft.length}/{MESSAGE_MAX} characters</small>
      <FailureNote failure={failure} onRetry={onSend}/>
      <button type="submit" className="support-primary" disabled={sending||!draft.trim()}><Send aria-hidden="true"/>{sending?'Sending…':'Send'}</button>
    </form>}
  </section>
}

export default function SupportChatPanel({config,onClose}:{config:SupportConfig;onClose:()=>void}){
  const dialogRef=useDialog(onClose)
  const [threads,setThreads]=useState<SupportThread[]>([])
  const [listState,setListState]=useState<LoadState>('loading')
  const [listError,setListError]=useState('')
  const [bookings,setBookings]=useState<SupportBooking[]>([])
  const [form,setForm]=useState<NewConversationDraft>({topic:'booking',bookingId:'',message:''})
  const [active,setActive]=useState<SupportThread|null>(null)
  const [messages,setMessages]=useState<SupportMessage[]>([])
  const [threadState,setThreadState]=useState<LoadState>('loading')
  const [draft,setDraft]=useState('')
  const [sending,setSending]=useState(false)
  const [failure,setFailure]=useState<SendFailure|null>(null)
  const threadHeading=useRef<HTMLHeadingElement>(null)
  const newMessage=useRef<HTMLTextAreaElement>(null)
  const latest=useRef<{id:string;after:string|null}>({id:'',after:null})

  const loadThreads=useCallback(async()=>{
    setListState(current=>current==='ready'?current:'loading')
    try{setThreads((await apiFetch<ThreadListResponse>('/support/threads')).items);setListState('ready')}
    catch(error){setListError(supportErrorText(error));setListState('error')}
  },[])
  useEffect(()=>{
    void loadThreads()
    // Only the user's own bookings come back from the API; the picker is optional, so failures leave it empty.
    apiFetch<SupportBooking[]>('/bookings').then(items=>setBookings(Array.isArray(items)?items:[])).catch(()=>setBookings([]))
  },[loadThreads])

  useEffect(()=>{latest.current={id:active?.id||'',after:messages.length?messages[messages.length-1].created_at:null}},[active?.id,messages])
  // Move focus into the newly shown thread after it renders, so Escape/Tab keep working once the form that had focus is gone.
  useEffect(()=>{if(active?.id)threadHeading.current?.focus()},[active?.id])
  // While sending, the disabled Send button drops focus to <body>; bring it back so Escape and Tab still reach the dialog.
  useEffect(()=>{
    const panel=dialogRef.current
    if(sending||!panel||panel.contains(document.activeElement))return
    ;(panel.querySelector<HTMLElement>('.support-compose textarea, .support-new textarea')||panel).focus()
  },[sending,dialogRef])

  const openThread=useCallback(async(thread:SupportThread)=>{
    setActive(thread);setMessages([]);setThreadState('loading');setDraft('');setFailure(null)
    try{
      const page=await apiFetch<SupportMessagesPage>(messagesPath(thread.id))
      setActive(page.thread);setMessages(mergeMessages([],page.items));setThreadState('ready')
      setThreads(current=>current.map(item=>item.id===thread.id?{...item,unread:false}:item))
      notifySupportChanged()
    }catch{setThreadState('error')}
  },[])

  // Poll the open conversation every 10 s while this tab is visible; the panel is unmounted when closed.
  const activeId=active?.id
  useEffect(()=>{
    if(!activeId||threadState!=='ready')return
    let inFlight=false,stopped=false
    async function poll(){
      if(inFlight||document.visibilityState!=='visible')return
      inFlight=true
      try{
        const {id,after}=latest.current
        if(id!==activeId)return
        const page=await apiFetch<SupportMessagesPage>(messagesPath(id,after))
        if(stopped)return
        setActive(page.thread)
        if(page.items.length){setMessages(current=>mergeMessages(current,page.items));notifySupportChanged()}
      }catch{/* keep what is shown; the next tick tries again */}
      finally{inFlight=false}
    }
    const timer=window.setInterval(()=>{void poll()},THREAD_POLL_MS)
    const onVisibility=()=>{if(document.visibilityState==='visible')void poll()}
    document.addEventListener('visibilitychange',onVisibility)
    return()=>{stopped=true;window.clearInterval(timer);document.removeEventListener('visibilitychange',onVisibility)}
  },[activeId,threadState])

  async function sendReply(){
    if(!active||sending||!draft.trim())return
    setSending(true);setFailure(null)
    try{
      const result=await postSupportMessage(apiFetch,active.id,draft)
      setActive(result.thread);setMessages(current=>mergeMessages(current,[result.message]));setDraft('')
      void loadThreads()
    }catch(error){
      const problem=sendFailure(error);setFailure(problem)
      if(problem.kind==='closed')setActive(current=>current&&{...current,status:'closed'})
    }finally{setSending(false)}
  }
  async function createThread(){
    if(sending||!form.message.trim())return
    setSending(true);setFailure(null)
    try{
      const result=await startSupportThread(apiFetch,form)
      setForm(current=>({...current,bookingId:'',message:''}))
      setActive(result.thread);setMessages(mergeMessages([],result.messages));setThreadState('ready');setDraft('')
      void loadThreads()
    }catch(error){setFailure(sendFailure(error))}
    finally{setSending(false)}
  }
  function backToList(topic?:SupportTopic){
    setActive(null);setMessages([]);setFailure(null);setDraft('')
    if(topic)setForm(current=>({...current,topic}))
    void loadThreads()
    setTimeout(()=>(topic?newMessage.current:dialogRef.current)?.focus(),0)
  }

  return <SupportPanelFrame config={config} onClose={onClose} dialogRef={dialogRef}>
    {active
      ?<SupportThreadView thread={active} messages={messages} state={threadState} draft={draft} sending={sending} failure={failure} headingRef={threadHeading}
        onDraft={value=>{setDraft(value);if(failure?.kind!=='closed')setFailure(null)}} onSend={()=>void sendReply()} onBack={()=>backToList()} onRetryLoad={()=>void openThread(active)} onStartNew={()=>backToList(active.topic)}/>
      :<>
        <h3 className="support-section-title">Your conversations</h3>
        <SupportThreadList state={listState} threads={threads} errorText={listError} onOpen={thread=>void openThread(thread)} onRetry={()=>void loadThreads()}/>
        <NewSupportConversation {...form} bookings={bookings} sending={sending} failure={failure} messageRef={newMessage}
          onChange={patch=>{setForm(current=>({...current,...patch}));setFailure(null)}} onSubmit={()=>void createThread()}/>
      </>}
  </SupportPanelFrame>
}

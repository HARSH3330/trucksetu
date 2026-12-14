import {useCallback,useEffect,useState,type FormEvent,type ReactNode} from 'react'
import {RefreshCw,Send} from 'lucide-react'
import {ApiError,apiFetch} from '../lib/api'
import {ADMIN_STATUS_FILTERS,MESSAGE_MAX,RATE_LIMIT_MESSAGE,SUPPORT_TOPICS,adminSupportPath,adminThreadPath,changeSupportStatus,closeReasonError,postAdminSupportMessage,statusLabel,supportErrorText,topicLabel,type AdminSupportDetail,type AdminSupportFilters,type AdminSupportPage,type AdminSupportThread,type SupportTopic} from '../lib/support'
import './SupportChat.css'

const words=(value:string)=>value.replaceAll('_',' ')
const when=(iso:string)=>new Date(iso).toLocaleString('en-IN',{day:'numeric',month:'short',hour:'numeric',minute:'2-digit'})

export function AdminSupportList({items,selectedId,onSelect}:{items:AdminSupportThread[];selectedId:string;onSelect:(thread:AdminSupportThread)=>void}){
  if(!items.length)return <p className="support-empty">No support conversations match these filters.</p>
  return <div className="support-inbox-list"><ul>{items.map(thread=><li key={thread.id}>
    <button type="button" className={`support-thread-item${thread.unread?' unread':''}`} aria-current={thread.id===selectedId?'true':undefined} onClick={()=>onSelect(thread)}>
      <span className="support-thread-top"><b>{thread.public_id}</b>{thread.unread&&<em className="support-unread">Unread</em>}</span>
      <small>{thread.user.name} · {topicLabel(thread.topic)}{thread.booking_public_id?` · Booking ${thread.booking_public_id}`:''}</small>
      <span className="support-preview">{thread.last_message_preview}</span>
      <span className="support-thread-foot"><span className={`support-status status-${thread.status}`}>{statusLabel(thread.status)}</span><time dateTime={thread.last_message_at}>{when(thread.last_message_at)}</time></span>
    </button>
  </li>)}</ul></div>
}

export function CloseSupportForm({publicId,reason,confirming,busy,error,onReason,onContinue,onConfirm,onCancel}:{publicId:string;reason:string;confirming:boolean;busy:boolean;error:string;onReason:(value:string)=>void;onContinue:()=>void;onConfirm:()=>void;onCancel:()=>void}){
  const problem=closeReasonError(reason)
  const submit=(event:FormEvent)=>{event.preventDefault();if(busy)return;if(confirming)onConfirm();else if(!problem)onContinue()}
  return <form className="admin-status-form support-close-form" onSubmit={submit} onKeyDown={event=>{if(event.key==='Escape'&&!busy)onCancel()}}>
    <h4>Close {publicId}</h4>
    {!confirming?<>
      <label htmlFor="support-close-reason">Reason for closing (kept in the audit log, 3–500 characters)</label>
      <textarea id="support-close-reason" required minLength={3} maxLength={500} value={reason} disabled={busy} onChange={event=>onReason(event.target.value)}/>
      <div className="admin-actions"><button type="submit" disabled={busy||Boolean(problem)}>Continue</button><button type="button" className="secondary" disabled={busy} onClick={onCancel}>Cancel</button></div>
    </>:<>
      <p><b>Reason:</b> {reason.trim()}</p>
      <p>The user cannot reply to a closed conversation; they will need to start a new one. You can still reopen it here.</p>
      {error&&<p role="alert" className="form-error">{error}</p>}
      <div className="admin-actions"><button type="submit" disabled={busy}>{busy?'Closing…':'Confirm close'}</button><button type="button" className="secondary" disabled={busy} onClick={onCancel}>Cancel</button></div>
    </>}
  </form>
}

const SENDER_LABEL={admin:'TransivoX Support',system:'Notice'} as const

export function AdminSupportThreadDetail({detail,draft,sending,failure,busy,onDraft,onSend,onStatus,onStartClose,closeForm}:{detail:AdminSupportDetail;draft:string;sending:boolean;failure:string;busy:boolean;onDraft:(value:string)=>void;onSend:()=>void;onStatus:(status:'resolved'|'open')=>void;onStartClose:()=>void;closeForm?:ReactNode}){
  const {thread,booking,items}=detail
  const closed=thread.status==='closed'
  const submit=(event:FormEvent)=>{event.preventDefault();if(!sending&&draft.trim())onSend()}
  return <article className="support-inbox-detail" aria-labelledby="admin-support-thread-title">
    <header>
      <h3 id="admin-support-thread-title" tabIndex={-1}>{thread.public_id} · {topicLabel(thread.topic)}</h3>
      <span className={`support-status status-${thread.status}`}>{statusLabel(thread.status)}</span>
    </header>
    <dl className="support-context">
      <div><dt>User</dt><dd>{thread.user.name}</dd></div>
      <div><dt>Roles</dt><dd>{thread.user.roles.map(words).join(', ')||'none'}</dd></div>
      <div><dt>Phone</dt><dd>{thread.user.masked_phone||'Not added'}</dd></div>
      <div><dt>Booking</dt><dd>{booking?`${booking.public_id} · ${words(booking.status)}`:'Not linked'}</dd></div>
    </dl>
    <ol className="support-messages" aria-label="Messages">{items.map(message=><li key={message.id} className={`support-msg ${message.sender_role==='admin'?'mine':message.sender_role==='system'?'notice':'support'}`}>
      <span className="support-msg-sender">{message.sender_role==='user'?thread.user.name:SENDER_LABEL[message.sender_role]}</span><p>{message.body}</p><time dateTime={message.created_at}>{when(message.created_at)}</time>
    </li>)}</ol>
    {!items.length&&<p className="support-muted">No messages yet.</p>}
    {!closed&&<form className="support-compose" onSubmit={submit}>
      <label htmlFor="admin-support-reply">Reply to user</label>
      <textarea id="admin-support-reply" rows={3} maxLength={MESSAGE_MAX} value={draft} disabled={sending} onChange={event=>onDraft(event.target.value)}/>
      {failure&&<p role="alert" className="support-error">{failure}</p>}
      <div className="admin-actions"><button type="submit" className="support-primary" disabled={sending||!draft.trim()}><Send aria-hidden="true"/>{sending?'Sending…':failure?'Retry':'Send reply'}</button></div>
    </form>}
    {closeForm||<div className="admin-actions support-status-actions">
      {['open','awaiting_user'].includes(thread.status)&&<button type="button" className="secondary" disabled={busy} onClick={()=>onStatus('resolved')}>Resolve</button>}
      {!closed&&<button type="button" className="secondary" disabled={busy} onClick={onStartClose}>Close</button>}
      {['resolved','closed'].includes(thread.status)&&<button type="button" className="secondary" disabled={busy} onClick={()=>onStatus('open')}>Reopen</button>}
    </div>}
  </article>
}

function adminSendError(error:unknown):string{
  if(error instanceof ApiError){
    if(error.status===409)return 'This conversation is closed. Reopen it before replying.'
    if(error.status===429)return RATE_LIMIT_MESSAGE
    if(error.status===403)return supportErrorText(error)
    if([400,422].includes(error.status)&&error.message)return error.message
  }
  return 'Reply not sent. Your text is kept; try again.'
}

const DEFAULT_FILTERS:AdminSupportFilters={status:'active',topic:'',q:'',unreadOnly:false,page:1}

export default function SupportInbox(){
  const [filters,setFilters]=useState<AdminSupportFilters>(DEFAULT_FILTERS)
  const [query,setQuery]=useState('')
  const [page,setPage]=useState<AdminSupportPage|null>(null)
  const [listState,setListState]=useState<'loading'|'ready'|'error'>('loading')
  const [listError,setListError]=useState('')
  const [selectedId,setSelectedId]=useState('')
  const [detail,setDetail]=useState<AdminSupportDetail|null>(null)
  const [detailState,setDetailState]=useState<'idle'|'loading'|'ready'|'error'>('idle')
  const [detailError,setDetailError]=useState('')
  const [draft,setDraft]=useState(''),[sending,setSending]=useState(false),[failure,setFailure]=useState('')
  const [busy,setBusy]=useState(false),[notice,setNotice]=useState('')
  const [closing,setClosing]=useState<{reason:string;confirming:boolean;error:string}|null>(null)

  const loadList=useCallback(async(current:AdminSupportFilters)=>{
    setListState('loading')
    try{setPage(await apiFetch<AdminSupportPage>(adminSupportPath(current)));setListState('ready')}
    catch(error){setListError(supportErrorText(error));setListState('error')}
  },[])
  useEffect(()=>{void loadList(filters)},[filters,loadList])

  async function select(thread:AdminSupportThread){
    setSelectedId(thread.id);setDetailState('loading');setDraft('');setFailure('');setClosing(null);setNotice('')
    try{
      setDetail(await apiFetch<AdminSupportDetail>(adminThreadPath(thread.id)));setDetailState('ready')
      setPage(current=>current&&{...current,items:current.items.map(item=>item.id===thread.id?{...item,unread:false}:item)})
      requestAnimationFrame(()=>document.getElementById('admin-support-thread-title')?.focus())
    }catch(error){setDetailError(supportErrorText(error));setDetailState('error')}
  }
  async function reply(){
    if(!detail||sending||!draft.trim())return
    setSending(true);setFailure('')
    try{
      const result=await postAdminSupportMessage(apiFetch,detail.thread.id,draft)
      setDetail(current=>current&&{...current,thread:{...current.thread,...result.thread},items:[...current.items.filter(item=>item.id!==result.message.id),result.message]})
      setDraft('');void loadList(filters)
    }catch(error){setFailure(adminSendError(error))}
    finally{setSending(false)}
  }
  async function setStatus(status:'resolved'|'closed'|'open',reason=''){
    if(!detail||busy)return
    setBusy(true);setNotice('')
    try{
      const result=await changeSupportStatus(apiFetch,detail.thread.id,status,reason)
      setDetail(current=>current&&{...current,thread:{...current.thread,...result.thread}})
      setClosing(null);setNotice(`${detail.thread.public_id} is now ${statusLabel(result.thread.status).toLowerCase()}.`);void loadList(filters)
    }catch(error){
      const text=error instanceof ApiError&&error.status===409?'The conversation already has that status. Refresh to see the latest.':error instanceof ApiError?supportErrorText(error):error instanceof Error?error.message:'Status could not be changed.'
      if(status==='closed')setClosing(current=>current&&{...current,error:text});else setNotice(text)
    }finally{setBusy(false)}
  }
  const update=(patch:Partial<AdminSupportFilters>)=>setFilters(current=>({...current,page:1,...patch}))

  return <section className="panel support-inbox" id="admin-support" aria-labelledby="admin-support-title">
    <div className="support-inbox-title"><h2 id="admin-support-title" tabIndex={-1}>Support inbox</h2><button type="button" className="secondary" onClick={()=>void loadList(filters)}><RefreshCw aria-hidden="true"/>Refresh</button></div>
    <p className="support-muted">Messages users send from the Help button. Replies show as “TransivoX Support”.</p>
    <form className="admin-search" onSubmit={event=>{event.preventDefault();update({q:query})}}>
      <label>Status<select value={filters.status} onChange={event=>update({status:event.target.value as AdminSupportFilters['status']})}>{ADMIN_STATUS_FILTERS.map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label>
      <label>Topic<select value={filters.topic} onChange={event=>update({topic:event.target.value as SupportTopic|''})}><option value="">Any topic</option>{SUPPORT_TOPICS.map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label>
      <label>Search reference, name, email or phone<input maxLength={100} value={query} onChange={event=>setQuery(event.target.value)}/></label>
      <label className="support-check"><input type="checkbox" checked={filters.unreadOnly} onChange={event=>update({unreadOnly:event.target.checked})}/>Unread only</label>
      <button>Search</button>
    </form>
    {notice&&<p role="status" className="support-notice">{notice}</p>}
    <div className="support-inbox-grid">
      <div>
        {listState==='loading'&&<p role="status" className="support-muted">Loading support conversations…</p>}
        {listState==='error'&&<div className="support-error-box"><p role="alert">{listError}</p><button type="button" className="secondary" onClick={()=>void loadList(filters)}>Retry</button></div>}
        {listState==='ready'&&page&&<>
          <AdminSupportList items={page.items} selectedId={selectedId} onSelect={thread=>void select(thread)}/>
          <p className="support-muted">Page {page.page} · {page.total} matching conversation{page.total===1?'':'s'}</p>
          <div className="admin-actions"><button type="button" className="secondary" disabled={filters.page<=1} onClick={()=>setFilters(current=>({...current,page:current.page-1}))}>Previous page</button><button type="button" className="secondary" disabled={page.page*page.page_size>=page.total} onClick={()=>setFilters(current=>({...current,page:current.page+1}))}>Next page</button></div>
        </>}
      </div>
      <div>
        {detailState==='idle'&&<p className="support-muted">Select a conversation to read and reply.</p>}
        {detailState==='loading'&&<p role="status" className="support-muted">Loading conversation…</p>}
        {detailState==='error'&&<div className="support-error-box"><p role="alert">{detailError}</p>{page?.items.find(item=>item.id===selectedId)&&<button type="button" className="secondary" onClick={()=>{const thread=page.items.find(item=>item.id===selectedId);if(thread)void select(thread)}}>Retry</button>}</div>}
        {detailState==='ready'&&detail&&<AdminSupportThreadDetail detail={detail} draft={draft} sending={sending} failure={failure} busy={busy}
          onDraft={value=>{setDraft(value);setFailure('')}} onSend={()=>void reply()} onStatus={status=>void setStatus(status)} onStartClose={()=>{setClosing({reason:'',confirming:false,error:''});setNotice('')}}
          closeForm={closing&&<CloseSupportForm publicId={detail.thread.public_id} reason={closing.reason} confirming={closing.confirming} busy={busy} error={closing.error}
            onReason={reason=>setClosing(current=>current&&{...current,reason,error:''})} onContinue={()=>setClosing(current=>current&&{...current,confirming:true})}
            onConfirm={()=>void setStatus('closed',closing.reason)} onCancel={()=>setClosing(null)}/>}/>}
      </div>
    </div>
  </section>
}

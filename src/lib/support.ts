import {ApiError,type CurrentUser} from './api'

/** Support chat contract v1 (docs/superpowers/specs/2026-12-08-support-chat-contract.md). */
export type SupportTopic='booking'|'payment'|'verification'|'account'|'other'
export type SupportStatus='open'|'awaiting_user'|'resolved'|'closed'
export type SupportSenderRole='user'|'admin'|'system'
export type SupportConfig={enabled:boolean;hours:string;reply_promise:string;online:boolean}
export interface SupportThread {
  id:string;public_id:string;topic:SupportTopic;status:SupportStatus
  booking_id:string|null;booking_public_id:string|null
  last_message_at:string;created_at:string;unread:boolean
}
export interface SupportMessage {id:string;sender_role:SupportSenderRole;body:string;created_at:string}
export interface AdminSupportThread extends SupportThread {
  user:{id:string;name:string;roles:string[];masked_phone:string|null}
  last_message_preview:string
}
export type SupportThreadList={items:SupportThread[]}
export type SupportThreadStarted={thread:SupportThread;messages:SupportMessage[]}
export type SupportMessagesPage={thread:SupportThread;items:SupportMessage[]}
export type SupportMessagePosted={thread:SupportThread;message:SupportMessage}
export type SupportUnreadCount={unread_count:number}
export type AdminSupportPage={items:AdminSupportThread[];total:number;page:number;page_size:number}
export type AdminSupportDetail={thread:AdminSupportThread;booking:{public_id:string;status:string}|null;items:SupportMessage[]}
export type AdminSupportStatusFilter='active'|SupportStatus|'all'
export type AdminSupportFilters={status:AdminSupportStatusFilter;topic:SupportTopic|'';q:string;unreadOnly:boolean;page:number}
/** The user's own bookings as returned by GET /bookings (same shape LiveCommunications uses). */
export type SupportBooking={id:string;public_id:string;status:string;pickup:string;destination:string}

export type Fetcher=(path:string,init?:RequestInit)=>Promise<unknown>

export const MESSAGE_MAX=2000
export const ADMIN_PAGE_SIZE=25
export const SUPPORT_TOPICS:[SupportTopic,string][]=[['booking','Booking'],['payment','Payment or refund'],['verification','KYC / verification'],['account','Account'],['other','Other']]
const STATUS_LABELS:Record<SupportStatus,string>={open:'Waiting for TransivoX',awaiting_user:'TransivoX replied',resolved:'Resolved',closed:'Closed'}
export const ADMIN_STATUS_FILTERS:[AdminSupportStatusFilter,string][]=[['active','Active'],['open','Open'],['awaiting_user','Awaiting user'],['resolved','Resolved'],['closed','Closed'],['all','All']]

export const SAFETY_NOTE="Don't share OTPs, passwords, card or Aadhaar numbers here."
export const OFFLINE_NOTE="We're offline right now"
export const CLOSED_MESSAGE='This conversation is closed. Please start a new one.'
export const RATE_LIMIT_MESSAGE="You're sending messages too quickly. Please wait a minute."
export const FORBIDDEN_MESSAGE='Your account does not have access to this.'
const SEND_FAILED='Message not sent. Your text is kept; try again.'

export const topicLabel=(topic:SupportTopic|string)=>SUPPORT_TOPICS.find(([value])=>value===topic)?.[1]??'Other'
export const statusLabel=(status:SupportStatus|string)=>STATUS_LABELS[status as SupportStatus]??status.replaceAll('_',' ')

const PRIVILEGED=['admin','superadmin']
/** Signed-in marketplace users only; admins answer from the Control Centre instead. */
export function canUseSupportChat(user:CurrentUser|null):boolean{
  return Boolean(user)&&!user!.roles.some(role=>PRIVILEGED.includes(role))
}

/** Null hides the launcher: disabled, missing endpoint (404) or any failure. */
export async function loadSupportConfig(fetcher:Fetcher):Promise<SupportConfig|null>{
  try{
    const config=await fetcher('/support/config') as SupportConfig|null
    return config&&config.enabled===true?config:null
  }catch{return null}
}

export async function loadSupportUnreadCount(fetcher:Fetcher):Promise<number>{
  return (await fetcher('/support/unread-count') as SupportUnreadCount).unread_count
}

export function messagesPath(threadId:string,after?:string|null):string{
  const base=`/support/threads/${encodeURIComponent(threadId)}/messages`
  return after?`${base}?${new URLSearchParams({after})}`:base
}

/** Adds polled messages to what is shown, oldest first, without duplicates. */
export function mergeMessages(existing:SupportMessage[],incoming:SupportMessage[]):SupportMessage[]{
  const byId=new Map(existing.map(item=>[item.id,item]))
  for(const item of incoming)byId.set(item.id,item)
  return [...byId.values()].sort((a,b)=>Date.parse(a.created_at)-Date.parse(b.created_at))
}

export async function startSupportThread(fetcher:Fetcher,{topic,bookingId,message}:{topic:SupportTopic;bookingId:string;message:string}):Promise<SupportThreadStarted>{
  return await fetcher('/support/threads',{method:'POST',body:JSON.stringify({topic,booking_id:bookingId||null,message:message.trim()})}) as SupportThreadStarted
}

export async function postSupportMessage(fetcher:Fetcher,threadId:string,body:string):Promise<SupportMessagePosted>{
  return await fetcher(`/support/threads/${encodeURIComponent(threadId)}/messages`,{method:'POST',body:JSON.stringify({body:body.trim()})}) as SupportMessagePosted
}

export type SendFailure={kind:'closed'|'rate'|'failed'|'signed-out';message:string}
/** Turns a failed send into words for the user; the draft is always kept by the caller. */
export function sendFailure(error:unknown):SendFailure{
  if(error instanceof ApiError){
    if(error.status===409)return {kind:'closed',message:CLOSED_MESSAGE}
    if(error.status===429)return {kind:'rate',message:RATE_LIMIT_MESSAGE}
    if(error.status===401)return {kind:'signed-out',message:'Your session ended. Sign in again to send this message.'}
    if([400,404,422].includes(error.status)&&error.message)return {kind:'failed',message:error.message}
  }
  return {kind:'failed',message:SEND_FAILED}
}

export function supportErrorText(error:unknown):string{
  if(error instanceof ApiError){
    if(error.status===403)return FORBIDDEN_MESSAGE
    if(error.status===401)return 'Sign in again to see support messages.'
    if(error.status===404)return 'Support chat is turned off or this conversation no longer exists.'
    if(error.status===429)return RATE_LIMIT_MESSAGE
  }
  return 'Support messages could not be loaded. Try again.'
}

export function adminSupportPath({status,topic,q,unreadOnly,page}:AdminSupportFilters):string{
  const params=new URLSearchParams({status,page:String(page),page_size:String(ADMIN_PAGE_SIZE)})
  if(topic)params.set('topic',topic)
  const search=q.trim().slice(0,100)
  if(search)params.set('q',search)
  if(unreadOnly)params.set('unread_only','true')
  return `/admin/support/threads?${params}`
}
export const adminThreadPath=(id:string)=>`/admin/support/threads/${encodeURIComponent(id)}`

export function closeReasonError(reason:string):string{
  const value=reason.trim()
  if(value.length<3)return 'Give a reason of at least 3 characters.'
  if(value.length>500)return 'Keep the reason under 500 characters.'
  return ''
}

export async function changeSupportStatus(fetcher:Fetcher,threadId:string,status:'resolved'|'closed'|'open',reason=''):Promise<{thread:AdminSupportThread}>{
  const body:{status:string;reason?:string}={status}
  if(status==='closed'){
    const problem=closeReasonError(reason)
    if(problem)throw new Error(problem)
    body.reason=reason.trim()
  }
  return await fetcher(`${adminThreadPath(threadId)}/status`,{method:'POST',body:JSON.stringify(body)}) as {thread:AdminSupportThread}
}

export async function postAdminSupportMessage(fetcher:Fetcher,threadId:string,body:string):Promise<{thread:AdminSupportThread;message:SupportMessage}>{
  return await fetcher(`${adminThreadPath(threadId)}/messages`,{method:'POST',body:JSON.stringify({body:body.trim()})}) as {thread:AdminSupportThread;message:SupportMessage}
}

/* Cross-screen signals: notification deep links and badge refreshes. */
export const OPEN_SUPPORT_EVENT='transivox:open-support'
export const SUPPORT_CHANGED_EVENT='transivox:support-changed'
export const OPEN_ADMIN_SUPPORT_EVENT='transivox:open-admin-support'
let adminInboxRequested=false

export function openSupportChat(){window.dispatchEvent(new Event(OPEN_SUPPORT_EVENT))}
export function notifySupportChanged(){window.dispatchEvent(new Event(SUPPORT_CHANGED_EVENT))}
/** The Control Centre may not be mounted yet, so remember the request until it is. */
export function requestAdminSupportInbox(){adminInboxRequested=true;window.dispatchEvent(new Event(OPEN_ADMIN_SUPPORT_EVENT))}
export function consumeAdminSupportRequest():boolean{const requested=adminInboxRequested;adminInboxRequested=false;return requested}

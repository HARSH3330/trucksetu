const API_BASE = (import.meta.env.VITE_API_URL || 'http://localhost:8000/api/v1').replace(/\/$/, '')
const API_TIMEOUT_MS = 15_000
let rotation: Promise<boolean> | null = null
let sessionGeneration = 0

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

type ApiErrorPayload = {detail?: unknown}
type ValidationDetail = {loc?: unknown; msg?: unknown}

const ERROR_FIELD_LABELS: Record<string,string> = {
  full_name: 'Full name', email: 'Email address', mobile: 'Mobile', password: 'Password', role: 'Account type',
}

function validationMessage(detail: ValidationDetail): string | null {
  if (typeof detail.msg !== 'string' || !detail.msg.trim()) return null
  const location = Array.isArray(detail.loc) ? detail.loc : []
  const field = [...location].reverse().find(value => typeof value === 'string' && value !== 'body')
  const label = typeof field === 'string' ? ERROR_FIELD_LABELS[field] || field.replaceAll('_',' ') : null
  let message = detail.msg.replace(/^Value error,\s*/i,'').trim()
  if (field === 'email' && /^value is not a valid email address/i.test(message)) message = 'Enter a valid email address.'
  else if (!/[.!?]$/.test(message)) message += '.'
  return label ? `${label}: ${message}` : message
}

export function apiErrorMessage(payload: unknown, fallback = 'Unable to complete the request'): string {
  if (!payload || typeof payload !== 'object') return fallback
  const detail = (payload as ApiErrorPayload).detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail)) {
    const messages = detail.map(item => item && typeof item === 'object' ? validationMessage(item as ValidationDetail) : null).filter(Boolean)
    if (messages.length) return messages.join(' ')
  }
  if (detail && typeof detail === 'object' && 'message' in detail) {
    const message = (detail as {message?: unknown}).message
    if (typeof message === 'string' && message.trim()) return message
  }
  return fallback
}

function refreshToken(): string | null {
  const legacy = localStorage.getItem('transivox_refresh_token')
  if (legacy) {
    sessionStorage.setItem('transivox_refresh_token', legacy)
    localStorage.removeItem('transivox_refresh_token')
  }
  return sessionStorage.getItem('transivox_refresh_token')
}

export function migrateLegacySession(): void {
  refreshToken()
}

export function saveSession(data: {access_token: string; refresh_token?: string}): void {
  sessionGeneration++
  localStorage.removeItem('transivox_explicit_signout')
  writeSession(data)
  localStorage.setItem('transivox_session_event',`login:${crypto.randomUUID()}`)
}

function writeSession(data: {access_token: string; refresh_token?: string}): void {
  sessionStorage.setItem('transivox_access_token', data.access_token)
  if(data.refresh_token)sessionStorage.setItem('transivox_refresh_token', data.refresh_token)
  else sessionStorage.removeItem('transivox_refresh_token')
  localStorage.removeItem('transivox_refresh_token')
}

export function clearSession(broadcast=true): void {
  sessionGeneration++
  sessionStorage.removeItem('transivox_access_token')
  sessionStorage.removeItem('transivox_refresh_token')
  localStorage.removeItem('transivox_refresh_token')
  if(broadcast)localStorage.setItem('transivox_session_event',`logout:${crypto.randomUUID()}`)
  if (typeof window !== 'undefined') window.dispatchEvent(new Event('transivox-session-cleared'))
}

export async function logoutSession(): Promise<void> {
  const token = refreshToken()
  // Nonsecret durable intent prevents an offline logout from being undone by
  // an HttpOnly cookie that this browser could not ask the server to revoke.
  localStorage.setItem('transivox_explicit_signout','true')
  clearSession()
  // Do not rotate credentials on logout or retry this mutation implicitly.
  await withSessionLock(()=>publicFetch(token?'/auth/logout':'/auth/session/logout', {method:'POST',...(token?{body:JSON.stringify({refresh_token:token})}:{})}))
}

async function withSessionLock<T>(operation:()=>Promise<T>):Promise<T>{
  if(typeof navigator!=='undefined'&&navigator.locks)return navigator.locks.request('transivox-browser-session',operation)
  return operation()
}

export function sessionFetch<T>(path:string,init:RequestInit):Promise<T>{return withSessionLock(()=>publicFetch<T>('/auth/session/'+path,init))}

export function watchSessionTabs(changed:(loggedIn:boolean)=>void):()=>void{
  const listener=(event:StorageEvent)=>{if(event.key==='transivox_session_event'){clearSession(false);changed(Boolean(event.newValue?.startsWith('login:')))}}
  window.addEventListener('storage',listener);return()=>window.removeEventListener('storage',listener)
}

export async function restoreSession():Promise<CurrentUser|null>{
  if(localStorage.getItem('transivox_explicit_signout')==='true')return null
  const legacy=refreshToken(),generation=sessionGeneration
  if(legacy||!sessionStorage.getItem('transivox_access_token')){
    const restored=await withSessionLock(async()=>{
      const response=await request(`${API_BASE}/auth/session/${legacy?'migrate':'refresh'}`,{method:'POST',...(legacy?{body:JSON.stringify({refresh_token:legacy})}:{})},false)
      if(generation!==sessionGeneration)return false
      if(response.status===401||response.status===404){sessionStorage.removeItem('transivox_refresh_token');return false}
      const data=await parse<{access_token:string}>(response)
      if(generation!==sessionGeneration)return false
      writeSession(data);return true
    })
    if(!restored)return null
  }
  return apiFetch<CurrentUser>('/auth/me')
}

async function parse<T>(response: Response): Promise<T> {
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new ApiError(response.status, apiErrorMessage(data))
  }
  return data as T
}

async function request(url: string, init: RequestInit, retryTransient = true): Promise<Response> {
  if(url.startsWith(API_BASE+'/auth/session/')){
    const headers=new Headers(init.headers);headers.set('X-TransivoX-CSRF','1')
    if(init.body&&!headers.has('Content-Type'))headers.set('Content-Type','application/json')
    init={...init,headers,credentials:'include'}
  }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), API_TIMEOUT_MS)
  const abort = () => controller.abort()
  init.signal?.addEventListener('abort', abort, {once: true})
  try {
    const response = await fetch(url, {...init, signal: controller.signal})
    if (retryTransient && (!init.method || init.method === 'GET') && [502, 503, 504].includes(response.status)) {
      return request(url, init, false)
    }
    return response
  } catch (error) {
    if (retryTransient && (!init.method || init.method === 'GET') && !controller.signal.aborted) {
      return request(url, init, false)
    }
    if (controller.signal.aborted && !init.signal?.aborted) throw new ApiError(408, 'The request took too long. Please try again.')
    if (error instanceof ApiError) throw error
    throw new ApiError(0, 'Unable to reach TransivoX. Check your connection and try again.')
  } finally {
    clearTimeout(timer)
    init.signal?.removeEventListener('abort', abort)
  }
}

async function rotateSession(): Promise<boolean> {
  if(localStorage.getItem('transivox_explicit_signout')==='true')return false
  const generation = sessionGeneration
  const token = refreshToken()
  const response = await request(`${API_BASE}/auth/${token?'refresh':'session/refresh'}`, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, ...(token?{body:JSON.stringify({refresh_token: token})}:{}),
  }, false)
  if (generation !== sessionGeneration) return false
  if (!response.ok) {
    clearSession()
    return false
  }
  const data = await response.json()
  if (generation !== sessionGeneration) return false
  writeSession(data)
  return true
}

async function rotateSessionOnce(): Promise<boolean> {
  if (!rotation) rotation = withSessionLock(()=>rotateSession()).finally(() => { rotation = null })
  return rotation
}

export async function apiFetch<T>(path: string, init: RequestInit = {}, retry = true): Promise<T> {
  const generation = sessionGeneration
  const token = sessionStorage.getItem('transivox_access_token')
  const headers = new Headers(init.headers)
  if (!headers.has('Content-Type') && init.body) headers.set('Content-Type', 'application/json')
  if (token) headers.set('Authorization', `Bearer ${token}`)
  const response = await request(`${API_BASE}${path}`, {...init, headers})
  if (generation !== sessionGeneration) throw new ApiError(401, 'Session changed. Sign in again if required.')
  if (response.status === 401 && retry) {
    const rotated = await rotateSessionOnce()
    if (generation !== sessionGeneration) throw new ApiError(401, 'Session changed. Sign in again if required.')
    if (rotated) return apiFetch<T>(path, init, false)
  }
  if (response.status === 401) clearSession()
  const data=await parse<T>(response)
  if (generation !== sessionGeneration) throw new ApiError(401, 'Session changed. Sign in again if required.')
  return data
}

export async function publicFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (!headers.has('Content-Type') && init.body) headers.set('Content-Type', 'application/json')
  return parse<T>(await request(`${API_BASE}${path}`, {...init, headers}))
}

export type MarketplaceRequest = {
  available_route_id?: string | null; booking_mode?: string; currency?: string;
  id: string; public_id: string; status: string; pickup_address: string; destination_address: string;
  pickup_date: string; pickup_time: string | null; cargo_category: string;
  cargo_weight_tonnes: string; vehicle_count: number; budget_amount: string | null;
}

export type Quote = {
  request_id?: string;
  available_route_id?: string | null; expires_at?: string | null; currency?: string;
  price_breakdown?: {label:string;amount:string}[]; inclusions?:string|null; exclusions?:string|null;
  id: string; service_mode: string; provider_name: string; verified: boolean;
  rating: string; completed_trips: number; cancellation_percent: string;
  vehicle_name: string; final_price: string; vehicles_offered: number;
  status: string; version: number; notes: string | null;
}

export type BookingResult = {
  id: string; public_id: string; trucks_allocated: number;
  total_amount: string; request_allocation: string;
}

export type ProviderProfile = {
  id: string; display_name: string; provider_type: string;
  kyc_status: string; active: boolean;
}

export type VehicleCategory = {
  id: string; name: string; body_type: string;
  min_capacity_tonnes: string; max_capacity_tonnes: string;
  internal_length_m?: string | null; internal_width_m?: string | null; internal_height_m?: string | null;
}

export type AvailableRoute = {
  vehicle_category_id: string;
  id: string; origin: string; destination: string; route_cities: string[];
  departure_at: string; departure_window_end: string | null; expected_arrival_at: string | null;
  remaining_capacity_tonnes: string; remaining_volume_m3: string;
  minimum_booking_tonnes: string; price_amount: string; price_basis: string;
  allowed_cargo_types: string[]; match_score: number;
  provider_name: string | null; provider_rating: string | null; provider_verified: boolean;
  vehicle_name: string | null;
}

export type CurrentUser = {id: string; full_name: string; roles: string[]; email?:string; email_verified?:boolean;mobile?:string|null;mobile_verified?:boolean}

export type Conversation = {
  id: string; booking_id: string; booking_public_id: string;
  status: string; role: string; last_read_at: string | null;
}
export type ChatMessage = {id: string; sender_id: string; body: string; created_at: string}
export type NotificationItem = {
  id: string; event_type: string; title: string; body: string; read: boolean; created_at: string;
  entity_type: string | null; entity_id: string | null; link_view: string | null;
}
export type NotificationFeed = {unread_count: number; items: NotificationItem[]}
export type NotificationUnreadCount = {unread_count: number; latest_at: string | null}
export type NotificationReadAll = {updated: number}
export type NotificationPreferences = {
  in_app: boolean; email: boolean; sms: boolean; whatsapp: boolean;
  quiet_hours_start: string | null; quiet_hours_end: string | null;
}

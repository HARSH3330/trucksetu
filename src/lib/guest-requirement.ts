/**
 * A signed-out visitor's requirement, kept in this browser tab until it is saved to an account.
 * It holds addresses: sessionStorage only, never logged, never put in the page address.
 */
export type GuestForm=Record<string,string|boolean>

const KEY='transivox_guest_requirement'
const VERSION=1
const MAX_AGE_MS=24*60*60*1000
/** Below the server's limit of 30,000 for len(json.dumps(payload)). */
const MAX_SIZE=25_000
const LAST_STEP=2

const inFlight=new Map<string,Promise<unknown>>()
let latestOwner='',clears=0

const isRecord=(value:unknown):value is Record<string,unknown>=>typeof value==='object'&&value!==null&&!Array.isArray(value)

/** Known fields of the expected type; everything else keeps the template's value. */
function pick(source:Record<string,unknown>,blank:GuestForm):GuestForm{
  const form:GuestForm={}
  for(const key of Object.keys(blank)){
    if(key==='__proto__'||key==='constructor'||key==='prototype')continue
    const value=Object.hasOwn(source,key)?source[key]:undefined
    form[key]=typeof value===typeof blank[key]?value as string|boolean:blank[key]
  }
  return form
}

const isBlank=(form:GuestForm,blank:GuestForm)=>Object.keys(form).every(key=>form[key]===blank[key])

/** Size as Python's json.dumps writes it: other than printable ASCII is \uXXXX, and ": " and ", " have spaces. */
function serverSize(form:Record<string,unknown>):number{
  return JSON.stringify(form).replace(/[^ -~]/g,'\\u0000').length+Math.max(0,Object.keys(form).length*2-1)
}

const clampStep=(step:unknown)=>typeof step==='number'&&Number.isFinite(step)?Math.min(LAST_STEP,Math.max(0,Math.trunc(step))):0

function remove():boolean{
  try{sessionStorage.removeItem(KEY);return true}catch{return false}
}

/** False means the entries are not kept (too large, or storage is blocked or full) and no older copy is left behind. */
export function saveGuestRequirement(form:GuestForm,step:number,blank:GuestForm,now=Date.now()):boolean{
  try{
    const known=pick(form,blank)
    if(isBlank(known,blank))return remove()
    if(serverSize(known)<=MAX_SIZE){
      sessionStorage.setItem(KEY,JSON.stringify({version:VERSION,savedAt:now,step:clampStep(step),form:known}))
      return true
    }
  }catch{/* storage blocked or full */}
  remove()
  return false
}

/** Stored data is untrusted: anything old, broken or oversized is removed and gives null. */
export function readGuestRequirement<T extends GuestForm>(blank:T,now=Date.now()):{form:T;step:number}|null{
  try{
    const raw=sessionStorage.getItem(KEY)
    if(raw===null)return null
    // Escaping never shortens text, so a longer entry cannot be within the limit. The extra covers version, date and step.
    if(raw.length<=MAX_SIZE+200){
      const saved:unknown=JSON.parse(raw)
      if(isRecord(saved)&&saved.version===VERSION&&typeof saved.savedAt==='number'&&saved.savedAt<=now&&now-saved.savedAt<=MAX_AGE_MS&&isRecord(saved.form)&&serverSize(saved.form)<=MAX_SIZE){
        const form=pick(saved.form,blank)
        if(!isBlank(form,blank))return {form:form as T,step:clampStep(saved.step)}
      }
    }
  }catch{/* storage blocked, or not JSON */}
  remove()
  return null
}

/** For sign-out and "Clear form". A save still running will no longer touch storage or be shared with later calls. */
export function clearGuestRequirement():void{
  clears++
  inFlight.clear()
  remove()
}

/** Removes the stored entry unless it has been edited since `sent` was taken. */
function removeIfSent(sent:GuestForm):void{
  try{
    const saved:unknown=JSON.parse(sessionStorage.getItem(KEY)??'null')
    const stored=isRecord(saved)&&isRecord(saved.form)?saved.form:{}
    if(Object.keys(sent).some(key=>Object.hasOwn(stored,key)&&typeof stored[key]===typeof sent[key]&&stored[key]!==sent[key]))return
  }catch{/* unreadable: nothing worth keeping */}
  remove()
}

/**
 * Saves the entries to the account of `owner` (the signed-in user's id). Calls for the same owner share the
 * request that is running, even if `form` differs; edits made meanwhile stay stored. The entry is removed only
 * after success, and a failure can be retried.
 */
export function saveGuestOnce<R>(owner:string,post:(form:GuestForm)=>Promise<R>,form:GuestForm):Promise<R>{
  if(!owner)return Promise.reject(new Error('Sign in to save your load.'))
  latestOwner=owner
  const running=inFlight.get(owner)
  if(running)return running as Promise<R>
  const sent={...form},startedAt=clears
  const request:Promise<R>=Promise.resolve().then(()=>post(sent)).then(result=>{
    if(clears===startedAt&&latestOwner===owner)removeIfSent(sent)
    return result
  }).finally(()=>{if(inFlight.get(owner)===request)inFlight.delete(owner)})
  inFlight.set(owner,request)
  return request
}

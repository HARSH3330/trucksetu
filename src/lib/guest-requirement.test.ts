import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import {clearGuestRequirement,readGuestRequirement,saveGuestOnce,saveGuestRequirement,type GuestForm} from './guest-requirement'
import {clearSession,saveSession} from './api'

const KEY='transivox_guest_requirement'
const HOUR=3_600_000
const NOW=1_800_000_000_000
const blank={pickup_city:'',pickup_address:'',notes:'',fragile:false,pickup_pin_confirmed:true}
const filled={...blank,pickup_city:'Test City',pickup_address:'1 Example Road',fragile:true}

class MemoryStorage{
  values=new Map<string,string>()
  getItem(key:string){return this.values.get(key)??null}
  setItem(key:string,value:string){this.values.set(key,value)}
  removeItem(key:string){this.values.delete(key)}
}
let store:MemoryStorage,local:MemoryStorage
beforeEach(()=>{store=new MemoryStorage();local=new MemoryStorage();vi.stubGlobal('sessionStorage',store);vi.stubGlobal('localStorage',local);clearGuestRequirement()})
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks()})

const entry=(over:Record<string,unknown>={})=>JSON.stringify({version:1,savedAt:NOW,step:1,form:filled,...over})
function deferred<T>(){let resolve!:(value:T)=>void,reject!:(error:unknown)=>void;const promise=new Promise<T>((yes,no)=>{resolve=yes;reject=no});return {promise,resolve,reject}}

describe('keeping a guest requirement',()=>{
  it('round-trips the form and step in sessionStorage only',()=>{
    expect(saveGuestRequirement(filled,2,blank,NOW)).toBe(true)
    expect(readGuestRequirement(blank,NOW+HOUR)).toEqual({form:filled,step:2})
    expect([...store.values.keys()]).toEqual([KEY])
    expect(local.values.size).toBe(0)
  })
  it('removes the entry when the form is blank again, whatever the key order',()=>{
    saveGuestRequirement(filled,1,blank,NOW)
    expect(saveGuestRequirement(Object.fromEntries(Object.entries(blank).reverse()),1,blank,NOW)).toBe(true)
    expect(store.values.size).toBe(0)
  })
  it('never stores fields outside the template',()=>{
    saveGuestRequirement({...filled,secret:'x'},0,blank,NOW)
    expect(store.getItem(KEY)).not.toContain('secret')
  })
  it('counts like Python json.dumps, separators and escapes included',()=>{
    // {"notes": "…"} is 13 characters around the text
    const small={notes:''}
    expect(saveGuestRequirement({notes:'a'.repeat(24_987)},0,small,NOW)).toBe(true)
    expect(saveGuestRequirement({notes:'a'.repeat(24_988)},0,small,NOW)).toBe(false)
    expect(store.values.size).toBe(0)
    expect(saveGuestRequirement({notes:'क'.repeat(4_164)},0,small,NOW)).toBe(true)
    expect(saveGuestRequirement({notes:'क'.repeat(4_165)},0,small,NOW)).toBe(false)
    expect(saveGuestRequirement({notes:'😀'.repeat(2_083)},0,small,NOW)).toBe(false)
    expect(saveGuestRequirement({notes:'\u007f'.repeat(4_165)},0,small,NOW)).toBe(false)
    expect(saveGuestRequirement({notes:'\n'.repeat(12_494)},0,small,NOW)).toBe(false)
  })
  it('never throws when storage is blocked or full',()=>{
    const denied=()=>{throw new Error('denied')}
    vi.stubGlobal('sessionStorage',{getItem:denied,setItem:denied,removeItem:denied})
    expect(saveGuestRequirement(filled,0,blank,NOW)).toBe(false)
    expect(readGuestRequirement(blank,NOW)).toBeNull()
    expect(()=>clearGuestRequirement()).not.toThrow()
    vi.stubGlobal('sessionStorage',undefined)
    expect(saveGuestRequirement(filled,0,blank,NOW)).toBe(false)
    expect(readGuestRequirement(blank,NOW)).toBeNull()
  })
  it('drops the older copy when the newer one cannot be written',()=>{
    saveGuestRequirement(filled,0,blank,NOW)
    store.setItem=()=>{throw new Error('quota')}
    expect(saveGuestRequirement({...filled,notes:'new'},0,blank,NOW)).toBe(false)
    expect(store.values.size).toBe(0)
  })
})

describe('reading untrusted entries',()=>{
  it('keeps known fields of the right type and blanks the rest',()=>{
    store.setItem(KEY,entry({form:{pickup_city:'Test City',fragile:'yes',notes:5,extra:'x'}}))
    expect(readGuestRequirement(blank,NOW)).toEqual({form:{...blank,pickup_city:'Test City'},step:1})
  })
  it.each([[-3,0],[9,2],[1.7,1],['2',0],[null,0]])('turns step %s into %s',(step,expected)=>{
    store.setItem(KEY,entry({step}))
    expect(readGuestRequirement(blank,NOW)?.step).toBe(expected)
  })
  it('keeps an entry for 24 hours and no longer',()=>{
    store.setItem(KEY,entry())
    expect(readGuestRequirement(blank,NOW+24*HOUR)).not.toBeNull()
    expect(readGuestRequirement(blank,NOW+24*HOUR+1)).toBeNull()
    expect(store.values.size).toBe(0)
  })
  it.each([
    ['future date',entry({savedAt:NOW+1})],['missing date',entry({savedAt:undefined})],['text date',entry({savedAt:'now'})],
    ['wrong version',entry({version:2})],['not JSON','{oops'],['null','null'],['a list','[]'],['list form',entry({form:[]})],['no form',entry({form:null})],
    ['no usable field',entry({form:{other:'x'}})],
    ['oversized text',entry({form:{...filled,notes:'a'.repeat(30_000)}})],['oversized Hindi',entry({form:{...filled,notes:'क'.repeat(5_000)}})],
  ])('removes an entry with %s',(_name,raw)=>{
    store.setItem(KEY,raw)
    expect(readGuestRequirement(blank,NOW)).toBeNull()
    expect(store.values.size).toBe(0)
  })
  it('cannot be used to change prototypes',()=>{
    store.setItem(KEY,`{"version":1,"savedAt":${NOW},"step":0,"form":{"pickup_city":"Test City","__proto__":{"notes":"bad"},"constructor":"bad"}}`)
    const result=readGuestRequirement(blank,NOW)!
    expect(result.form).toEqual({...blank,pickup_city:'Test City'})
    expect(Object.getPrototypeOf(result.form)).toBe(Object.prototype)
    expect(({} as Record<string,unknown>).notes).toBeUndefined()
  })
  it('does not change the template',()=>{
    saveGuestRequirement(filled,0,blank,NOW);readGuestRequirement(blank,NOW)!.form.pickup_city='Changed'
    expect(blank.pickup_city).toBe('')
  })
})

describe('saving to the account once',()=>{
  beforeEach(()=>{saveGuestRequirement(filled,2,blank,NOW)})
  const kept=()=>readGuestRequirement(blank,NOW)?.form

  it('shares one request between concurrent calls and clears after success',async()=>{
    const wait=deferred<string>(),post=vi.fn((_form:GuestForm)=>wait.promise)
    const first=saveGuestOnce('user-a',post,filled),second=saveGuestOnce('user-a',post,filled)
    await Promise.resolve();expect(kept()).toEqual(filled)
    wait.resolve('draft-1')
    expect(await Promise.all([first,second])).toEqual(['draft-1','draft-1'])
    expect(post).toHaveBeenCalledTimes(1);expect(post).toHaveBeenCalledWith(filled)
    expect(kept()).toBeUndefined()
  })
  it('keeps the entry after a failure and allows a retry',async()=>{
    const post=vi.fn((_form:GuestForm)=>Promise.resolve('draft-1')).mockRejectedValueOnce(new Error('offline'))
    await expect(saveGuestOnce('user-a',post,filled)).rejects.toThrow('offline')
    expect(kept()).toEqual(filled)
    await expect(saveGuestOnce('user-a',post,filled)).resolves.toBe('draft-1')
    expect(kept()).toBeUndefined()
  })
  it('allows a retry when post throws at once',async()=>{
    await expect(saveGuestOnce('user-a',()=>{throw new Error('broken')},filled)).rejects.toThrow('broken')
    await expect(saveGuestOnce('user-a',async()=>'ok',filled)).resolves.toBe('ok')
  })
  it('clears an entry re-saved unchanged while the request was running',async()=>{
    const wait=deferred<string>(),saving=saveGuestOnce('user-a',()=>wait.promise,filled)
    saveGuestRequirement({...filled},0,blank,NOW+5);wait.resolve('ok');await saving
    expect(store.values.size).toBe(0)
  })
  it('keeps newer edits made while the request was running',async()=>{
    const wait=deferred<string>(),saving=saveGuestOnce('user-a',()=>wait.promise,filled)
    saveGuestRequirement({...filled,notes:'newer'},2,blank,NOW);wait.resolve('ok');await saving
    expect(kept()?.notes).toBe('newer')
  })
  it('sends the entries as they were when saving began',async()=>{
    const form={...filled},post=vi.fn(async(sent:GuestForm)=>sent.notes)
    const saving=saveGuestOnce('user-a',post,form);form.notes='later'
    expect(await saving).toBe('')
  })
  it('does not bring entries back after a clear, or remove what was entered since',async()=>{
    const wait=deferred<string>(),saving=saveGuestOnce('user-a',()=>wait.promise,filled)
    clearGuestRequirement();expect(store.values.size).toBe(0)
    saveGuestRequirement(filled,1,blank,NOW)
    wait.resolve('ok');await saving
    expect(kept()).toEqual(filled)
  })
  it('stays empty when a cleared request fails',async()=>{
    const wait=deferred<string>(),saving=saveGuestOnce('user-a',()=>wait.promise,filled)
    clearGuestRequirement();wait.reject(new Error('offline'))
    await expect(saving).rejects.toThrow('offline');expect(store.values.size).toBe(0)
  })
  it('never hands one account the request of another, and the first cannot clear for the second',async()=>{
    const a=deferred<string>(),b=deferred<string>()
    const first=saveGuestOnce('user-a',()=>a.promise,filled),second=saveGuestOnce('user-b',()=>b.promise,filled)
    a.resolve('draft-a');expect(await first).toBe('draft-a')
    expect(kept()).toEqual(filled)
    b.reject(new Error('offline'));await expect(second).rejects.toThrow('offline')
    expect(kept()).toEqual(filled)
  })
  it('sends nothing without a signed-in owner',async()=>{
    const post=vi.fn(async()=>'ok')
    await expect(saveGuestOnce('',post,filled)).rejects.toThrow('Sign in')
    expect(post).not.toHaveBeenCalled();expect(kept()).toEqual(filled)
  })
  it('still succeeds when storage is blocked',async()=>{
    vi.stubGlobal('sessionStorage',undefined)
    await expect(saveGuestOnce('user-a',async()=>'ok',filled)).resolves.toBe('ok')
  })
})

it('survives the session changes that sign-in and token expiry make',()=>{
  saveGuestRequirement(filled,2,blank,NOW)
  saveSession({access_token:'test'});clearSession()
  expect(readGuestRequirement(blank,NOW)).toEqual({form:filled,step:2})
})

it('never logs entries',async()=>{
  const spies=(['log','info','warn','error','debug'] as const).map(name=>vi.spyOn(console,name).mockImplementation(()=>{}))
  store.setItem(KEY,'{"pickup_address":"1 Example Road"');readGuestRequirement(blank,NOW)
  saveGuestRequirement({...filled,notes:'a'.repeat(30_000)},0,blank,NOW)
  await saveGuestOnce('user-a',async()=>{throw new Error('offline')},filled).catch(()=>{})
  spies.forEach(spy=>expect(spy).not.toHaveBeenCalled())
})

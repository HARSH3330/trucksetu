import {describe,expect,it} from 'vitest'
import {addLoads,contactGateMessage,driverChoice,loadOpenLoads,loadProviderWorkspace,truckGateMessage} from './provider-loads'

const demand={id:'d1'}
function fake(responses:Record<string,unknown|Error>){
  const calls:string[]=[]
  const fetch=async<T>(path:string):Promise<T>=>{calls.push(path);const value=responses[path];if(value instanceof Error)throw value;if(value===undefined)throw new Error('unexpected '+path);return value as T}
  return {fetch,calls}
}

describe('provider workspace loading',()=>{
  it('shows open requirements to a truck owner who has no provider profile yet',async()=>{
    const {fetch}=fake({'/demands?pickup=':[demand],'/providers/me':new Error('Finish your verification profile before sending a price.'),'/demand-bids/mine':new Error('forbidden'),'/demand-selections/mine':new Error('forbidden'),'/carrier-vehicles':[]})
    const result=await loadProviderWorkspace(fetch,new URLSearchParams({pickup:''}))
    expect(result.demands).toEqual([demand])
    expect(result.profile).toBeNull()
    expect(result.canBid).toBe(false)
    expect(result.bids).toEqual([]);expect(result.selections).toEqual([]);expect(result.drivers).toEqual([])
    expect(result.unavailable).toEqual([])
  })
  it('lets only an active verified provider bid',async()=>{
    const verified={id:'p1',kyc_status:'verified',active:true}
    const {fetch,calls}=fake({'/demands?':[demand],'/providers/me':verified,'/demand-bids/mine':[],'/demand-selections/mine':[],'/carrier-vehicles':[{id:'v1'}],'/providers/p1/drivers':[{id:'r1'}]})
    const result=await loadProviderWorkspace(fetch,new URLSearchParams())
    expect(result.canBid).toBe(true)
    expect(result.vehicles).toEqual([{id:'v1'}]);expect(result.drivers).toEqual([{id:'r1'}])
    expect(calls).toContain('/providers/p1/drivers')
    const pending=await loadProviderWorkspace(fake({'/demands?':[],'/providers/me':{...verified,kyc_status:'under_review'},'/demand-bids/mine':new Error('forbidden'),'/demand-selections/mine':new Error('forbidden'),'/carrier-vehicles':[],'/providers/p1/drivers':[]}).fetch,new URLSearchParams())
    expect(pending.canBid).toBe(false)
    expect(pending.unavailable).toEqual([])
  })
  it('names the sections a verified provider could not load instead of hiding them silently',async()=>{
    const {fetch}=fake({'/demands?':[],'/providers/me':{id:'p1',kyc_status:'verified',active:true},'/demand-bids/mine':new Error('down'),'/demand-selections/mine':[],'/carrier-vehicles':new Error('down'),'/providers/p1/drivers':[]})
    const result=await loadProviderWorkspace(fetch,new URLSearchParams())
    expect(result.unavailable).toEqual(['your bids','your trucks'])
  })
  it('still fails when the requirements themselves cannot be loaded',async()=>{
    const {fetch}=fake({'/demands?':new Error('Workspace down')})
    await expect(loadProviderWorkspace(fetch,new URLSearchParams())).rejects.toThrow('Workspace down')
  })
})

describe('fleet-owner readiness',()=>{
  it('says before bidding when the account needs a phone or a verified email or phone',()=>{
    expect(contactGateMessage({mobile:null,email_verified:true,mobile_verified:false})).toBe('Add a phone number to your account before you bid. Customers get this number after they pay.')
    expect(contactGateMessage({mobile:'+919800000000',email_verified:false,mobile_verified:false})).toBe('Verify your email or phone before you bid.')
    expect(contactGateMessage({mobile:'+919800000000',email_verified:true,mobile_verified:false})).toBeNull()
  })
  it('says before bidding when no truck is approved yet, and stays quiet when trucks could not be loaded',()=>{
    const truck={id:'t',status:'pending',document_eligible_today:false}
    expect(truckGateMessage([],true)).toBe('Add a truck and upload its documents before you bid. Our team reviews each truck; you can bid once one is approved.')
    expect(truckGateMessage([truck],true)).toBe('Your truck is waiting for review. You can bid once our team approves it and accepts its documents.')
    expect(truckGateMessage([{...truck,status:'approved'}],true)).toBe('Your truck is waiting for review. You can bid once our team approves it and accepts its documents.')
    expect(truckGateMessage([{...truck,status:'approved',document_eligible_today:true}],true)).toBeNull()
    expect(truckGateMessage([],false)).toBeNull()
  })
  it('explains why a driver cannot be assigned yet',()=>{
    const ready={id:'d',full_name:'A',active:true,kyc_status:'verified',contact_ready:true}
    expect(driverChoice(ready)).toEqual({eligible:true,reason:''})
    expect(driverChoice({...ready,contact_ready:false})).toEqual({eligible:false,reason:'needs a verified email or phone'})
    expect(driverChoice({...ready,kyc_status:'under_review'})).toEqual({eligible:false,reason:'verification not approved'})
    expect(driverChoice({...ready,active:false})).toEqual({eligible:false,reason:'inactive'})
  })
})

describe('paging through open loads',()=>{
  const page=(from:number,count:number)=>Array.from({length:count},(_,i)=>({id:'d'+(from+i)}))
  const ids=(items:{id:string}[])=>items.map(item=>item.id)
  it('asks for one page first and says when another may follow',async()=>{
    const {fetch,calls}=fake({'/demands?goods=x':page(1,30)})
    const result=await loadOpenLoads(fetch,new URLSearchParams({goods:'x'}))
    expect(result.demands).toHaveLength(30);expect(result.more).toBe(true)
    expect(calls).toEqual(['/demands?goods=x'])
  })
  it('has nothing more after a short or empty page',async()=>{
    expect((await loadOpenLoads(fake({'/demands?':page(1,29)}).fetch,new URLSearchParams())).more).toBe(false)
    expect(await loadOpenLoads(fake({'/demands?':[]}).fetch,new URLSearchParams())).toEqual({demands:[],more:false})
  })
  it('reloads every page already opened, so a refresh does not hide loads again',async()=>{
    const {fetch,calls}=fake({'/demands?goods=x':page(1,30),'/demands?goods=x&page=2':page(31,30),'/demands?goods=x&page=3':page(61,5)})
    const result=await loadOpenLoads(fetch,new URLSearchParams({goods:'x'}),3)
    expect(ids(result.demands)).toEqual(ids(page(1,65)));expect(result.more).toBe(false)
    expect(calls).toHaveLength(3)
  })
  it('stops early when the list became shorter',async()=>{
    const {fetch,calls}=fake({'/demands?':page(1,12)})
    expect((await loadOpenLoads(fetch,new URLSearchParams(),3)).demands).toHaveLength(12)
    expect(calls).toHaveLength(1)
  })
  it('never lists a load twice when the list moved between pages',()=>{
    expect(ids(addLoads(page(1,3) as never,page(3,3) as never))).toEqual(['d1','d2','d3','d4','d5'])
  })
  it('passes the opened pages and the "more" answer through the workspace',async()=>{
    const {fetch}=fake({'/demands?':page(1,30),'/demands?page=2':page(31,30),'/providers/me':new Error('no profile')})
    const result=await loadProviderWorkspace(fetch,new URLSearchParams(),2)
    expect(result.demands).toHaveLength(60);expect(result.more).toBe(true)
  })
})

import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import DemandComposer,{scheduleProblem} from './DemandComposer'
import source from './DemandComposer.tsx?raw'
import main from '../main.tsx?raw'
import {saveGuestRequirement} from '../lib/guest-requirement'
import type {CurrentUser} from '../lib/api'
import type {Draft} from '../lib/demand-types'

const blank={stops:'',pickup_lat:'',pickup_lng:'',pickup_pin_confirmed:true,destination_lat:'',destination_lng:'',destination_pin_confirmed:true,pickup_city:'',destination_city:'',pickup_address:'',destination_address:'',start:'',end:'',deadline:'',flexible:false,category:'',description:'',weight:'',weight_unit:'kg',length:'',width:'',height:'',packages:'',packaging:'',per_item:false,loading:false,unloading:false,fragile:false,budget:'',notes:''}
const person=(role:string)=>({id:'u1',full_name:'Fictional Person',roles:[role]}) as unknown as CurrentUser
const show=(props:Partial<React.ComponentProps<typeof DemandComposer>>={})=>renderToStaticMarkup(<DemandComposer user={null} onSignIn={()=>{}} config={null} onPublished={()=>{}} onCancel={()=>{}} {...props}/>)
const keep=(step:number)=>saveGuestRequirement({...blank,pickup_city:'Fictionpur',pickup_address:'12 Fictional Lane',category:'Packed cartons',packaging:'Cartons',per_item:true},step,blank)

beforeEach(()=>{
  const store=new Map<string,string>()
  vi.stubGlobal('sessionStorage',{getItem:(key:string)=>store.get(key)??null,setItem:(key:string,value:string)=>void store.set(key,value),removeItem:(key:string)=>void store.delete(key)})
})
afterEach(()=>vi.unstubAllGlobals())

describe('posting before signing in',()=>{
  it('shows the form, not a sign-in wall, and mentions the PAN check first',()=>{
    const html=show()
    expect(html).toContain('Pickup city or area')
    expect(html).toContain('one-time PAN check')
    expect(html).toContain('Address searches are shared with Google')
    expect(html).not.toContain('Keep your requirement in your account')
  })
  it('never offers Publish to a visitor on the last step',()=>{
    keep(2)
    const html=show()
    expect(html).toContain('Sign in to continue')
    expect(html).toContain('Fictionpur')
    expect(html).not.toMatch(/Publish requirement|Verify to publish|I have reviewed these details/)
  })
  it('hands the entries to a customer on the same step, as a draft being saved',()=>{
    keep(2)
    const html=show({user:person('customer')})
    expect(html).toContain('Saving your load to your account')
    expect(html).toContain('12 Fictional Lane')
    expect(html).toContain('I have reviewed these details')
  })
  it('does not show the entries to a truck owner, but lets them clear them',()=>{
    keep(1)
    const html=show({user:person('provider')})
    expect(html).toContain('Customer account required')
    expect(html).toContain('Clear form')
    expect(html).not.toContain('Fictional Lane')
  })
  it('never mixes the entries into a resumed draft',()=>{
    keep(0)
    const html=show({user:person('customer'),draft:{id:'d1',version:1,payload:{pickup_city:'Draftnagar'},updated_at:''} as Draft})
    expect(html).toContain('Draftnagar')
    expect(html).not.toContain('Fictional')
  })
  it('clears the entries on sign-out',()=>{
    const signOut=main.slice(main.indexOf('async function signOut()'),main.indexOf('await logoutSession()'))
    // A truck owner must sign out to reach a customer account, so their sign-out keeps the visitor's entries.
    expect(signOut).toContain("if(!user||user.roles.includes('customer'))clearGuestRequirement()")
  })
  it('clears them when another tab signs out, but not when a session merely expires',()=>{
    expect(main).toContain("if(!loggedIn&&localStorage.getItem('transivox_explicit_signout')==='true')clearGuestRequirement()")
  })
  it('explains why Publish is off when marketplace settings could not be loaded',()=>{
    keep(2)
    expect(show({user:person('customer'),configFailed:true})).toContain('Publishing is unavailable right now')
  })
})

describe('goods step',()=>{
  it('asks for one carton and how many when cartons were chosen',()=>{
    keep(1)
    const html=show()
    expect(html).toContain('Size of one carton')
    expect(html).toContain('How many cartons')
    expect(html).toContain('Length (metres)')
  })
})

describe('schedule check',()=>{
  const now=new Date(2026,11,28,10,0)
  it('accepts an ordered window far enough ahead',()=>expect(scheduleProblem({start:'2026-12-29T06:00',end:'2026-12-29T12:00',deadline:'2026-12-30T21:00'},now)).toBeNull())
  it.each([['empty','','',''],['reversed','2026-12-29T12:00','2026-12-29T06:00','2026-12-30T21:00'],['deadline before pickup ends','2026-12-29T06:00','2026-12-29T12:00','2026-12-29T09:00'],['already passed','2026-12-28T06:00','2026-12-28T12:00','2026-12-29T21:00']])('refuses a window that is %s',(_name,start,end,deadline)=>expect(scheduleProblem({start,end,deadline},now)).toBeTruthy())
  it('is repeated when publishing, because a draft can go out of date',()=>{
    expect(source.slice(source.indexOf('async function publish()'),source.indexOf('function next('))).toContain('scheduleProblem(form)')
  })
})

import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it} from 'vitest'
import FreeConnections,{creditWallet,feeName,usableCredits} from './FreeConnections'
import {captureReferral,readReferral} from '../lib/referral'
import {signupBody} from '../lib/signup'
import {connectionRefundMessage,connectionSettled} from '../lib/demand-types'

const now=new Date('2026-11-22T06:00:00Z')
const credit=(id:string,status:string,expires_at:string|null,kind='welcome')=>({id,status,kind,expires_at,label:'Platform connection fee waived'})

describe('free connections panel',()=>{
  it('counts only usable credits and shows when the next one expires',()=>{
    const credits=[credit('a','available','2027-02-20T06:00:00Z'),credit('b','redeemed','2027-02-20T06:00:00Z'),credit('c','expired','2026-11-01T00:00:00Z'),credit('d','available',null,'provider_failure')]
    expect(usableCredits(credits,now).map(x=>x.id)).toEqual(['a','d'])
    const html=renderToStaticMarkup(<FreeConnections credits={credits} referral={{enabled:false}} now={now}/>)
    expect(html).toContain('You have 2 free connections')
    expect(html).toContain('The connection fee is waived')
    expect(html).not.toContain('₹99')
    expect(html).toContain('20 Feb 2027')
    expect(html).not.toContain('Invite a business')
    expect(html).toContain('href="#rewards"')
  })
  it('names the configured fee instead of a fixed amount',()=>{
    const html=renderToStaticMarkup(<FreeConnections credits={[credit('a','available',null)]} referral={{enabled:false}} fee={{total:'9.00',currency:'INR'}} now={now}/>)
    expect(html).toContain('The ₹9.00 connection fee is waived')
    expect(feeName(null)).toBe('connection fee')
    expect(feeName({total:'not-a-number',currency:'INR'})).toBe('connection fee')
  })
  it('accepts the wrapped credits response and asks for PAN verification when credits are locked',()=>{
    const wrapped={credits:[credit('a','available','2027-02-20T06:00:00Z')],can_use_credits:false,verification_required_reason:'Verify your PAN to use your free connection.'}
    expect(creditWallet(wrapped)).toMatchObject({canUse:false,reason:'Verify your PAN to use your free connection.'})
    expect(usableCredits(wrapped,now).map(x=>x.id)).toEqual(['a'])
    const html=renderToStaticMarkup(<FreeConnections credits={wrapped} referral={{enabled:false}} now={now}/>)
    expect(html).toContain('Verify your PAN to use your free connection.')
    expect(html).not.toContain('Use my free connection')
  })
  it('treats a missing can_use_credits as usable and never crashes on odd payloads',()=>{
    expect(creditWallet({credits:[credit('a','available',null)]}).canUse).toBe(true)
    expect(creditWallet([credit('a','available',null)]).canUse).toBe(true)
    expect(creditWallet(null)).toEqual({credits:[],canUse:true,reason:null})
    expect(creditWallet({detail:'oops'}).credits).toEqual([])
    expect(creditWallet([null,{id:1},credit('b','available',null)]).credits.map(x=>x.id)).toEqual(['b'])
  })
  it('renders nothing when there is no credit and invites are off',()=>{
    expect(renderToStaticMarkup(<FreeConnections credits={[credit('b','redeemed',null)]} referral={{enabled:false}} now={now}/>)).toBe('')
  })
  it('shows the invite link and this month\'s rewards when invites are on',()=>{
    const html=renderToStaticMarkup(<FreeConnections credits={[]} referral={{enabled:true,code:'AB12CD34',link:'https://www.transivox.in/?ref=AB12CD34',monthly_limit:5,rewards_this_month:1,reward:'You and the business you invite each get one free connection.'}} now={now}/>)
    expect(html).toContain('Invite a business')
    expect(html).toContain('https://www.transivox.in/?ref=AB12CD34')
    expect(html).toContain('1 of 5 invite rewards used this month')
    expect(html).toMatch(/<button[^>]*>Copy invite link<\/button>/)
  })
})

describe('invite codes at sign-up',()=>{
  it('keeps a valid code from the link for sign-up and ignores anything else',()=>{
    const store=new Map<string,string>()
    const storage={getItem:(k:string)=>store.get(k)??null,setItem:(k:string,v:string)=>{store.set(k,v)}}
    captureReferral('?ref=ab12cd34',storage)
    expect(readReferral(storage)).toBe('AB12CD34')
    captureReferral('?ref=<script>',storage)
    expect(readReferral(storage)).toBe('AB12CD34')
    expect(signupBody({name:'A',email:'a@example.com',mobile:'',password:'x',role:'customer'},'p1',null,'AB12CD34')).toMatchObject({referral_code:'AB12CD34'})
    expect(signupBody({name:'A',email:'a@example.com',mobile:'',password:'x',role:'customer'},'p1',null)).not.toHaveProperty('referral_code')
  })
  it('never breaks when storage is blocked',()=>{
    const blocked={getItem:()=>{throw new Error('blocked')},setItem:()=>{throw new Error('blocked')}}
    expect(()=>captureReferral('?ref=AB12CD34',blocked)).not.toThrow()
    expect(readReferral(blocked)).toBeNull()
  })
})

describe('credit-waived connections',()=>{
  it('treats a waived connection like a paid one and says when the credit came back',()=>{
    expect(connectionSettled({status:'paid',payment_status:'waived'})).toBe(true)
    expect(connectionSettled({status:'paid',payment_status:'captured'})).toBe(true)
    expect(connectionSettled({status:'pending',payment_status:'waived'})).toBe(false)
    expect(connectionRefundMessage('credit_returned','0.00')).toBe('Connection cancelled. Your free connection is back in your account to use on another bid.')
  })
})

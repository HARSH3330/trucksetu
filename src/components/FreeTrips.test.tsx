import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it} from 'vitest'
import FreeTrips,{FreeTripsView,creditStatus,creditTitle} from './FreeTrips'
import {creditWallet,type ReferralInfo} from './FreeConnections'
import {FailureConfirmation} from './ConnectionFeeReview'
import {viewFromHash} from '../lib/routes'
import type {Selection} from '../lib/demand-types'

const now=new Date('2026-12-10T06:00:00Z')
const credit=(id:string,status:string,expires_at:string|null,kind='welcome')=>({id,status,kind,expires_at,label:'Platform connection fee waived'})
const off:ReferralInfo={enabled:false}
const on:ReferralInfo={enabled:true,code:'AB12CD34',link:'https://www.transivox.in/?ref=AB12CD34',monthly_limit:5,rewards_this_month:2,reward:'You and the business you invite each get one free connection.'}
const view=(props:Partial<React.ComponentProps<typeof FreeTripsView>>)=>renderToStaticMarkup(<FreeTripsView wallet={creditWallet([])} referral={off} fee={null} now={now} onVerify={()=>{}} {...props}/>)

describe('free trips & referrals page',()=>{
  it('has its own route',()=>{
    expect(viewFromHash('#rewards')).toBe('rewards')
  })
  it('lists each free connection with its expiry and whether it can be used',()=>{
    const html=view({wallet:creditWallet([credit('a','available','2027-03-10T06:00:00Z'),credit('b','redeemed',null,'provider_failure'),credit('c','expired','2026-11-01T00:00:00Z','referral')]),fee:{total:'9.00',currency:'INR'}})
    expect(html).toContain('<strong>1</strong> free connection ready to use')
    expect(html).toContain('waives the ₹9.00 connection fee')
    expect(html).toContain('Welcome free connection')
    expect(html).toContain('Expires on 10 Mar 2027')
    expect(html).toContain('Ready to use')
    expect(html).toContain('Given by support after a truck owner did not do the job')
    expect(html).toContain('Expired on 1 Nov 2026')
    expect(html).not.toContain('Verify your PAN')
  })
  it('never hard-codes the fee when the config is unavailable',()=>{
    const html=view({wallet:creditWallet([credit('a','available',null)])})
    expect(html).toContain('waives the connection fee')
    expect(html).not.toMatch(/₹\s?\d/)
  })
  it('asks for PAN verification when the server says credits are locked',()=>{
    const html=view({wallet:creditWallet({credits:[credit('a','available','2027-03-10T06:00:00Z')],can_use_credits:false,verification_required_reason:'Verify your PAN to use your free connection.'})})
    expect(html).toContain('Verify your PAN to use your free connection.')
    expect(html).toMatch(/<button type="button">Verify your PAN<\/button>/)
    expect(html).toContain('Locked until your PAN is verified')
    expect(html).toContain('waiting for you')
  })
  it('hides referrals when promotions are off but always explains support credits',()=>{
    const html=view({})
    expect(html).not.toContain('Your referral code')
    expect(html).toContain('You have no free connections yet.')
    expect(html).toContain('If a truck owner fails to do the job, TransivoX support can give you a free connection')
  })
  it('shows the code, invite link, rules and counts when referrals are on',()=>{
    const html=view({referral:{...on,counts:{pending:1,rewarded:2,limit_reached:0}},copied:'link',canShare:true,onShare:()=>{}})
    expect(html).toContain('<code>AB12CD34</code>')
    expect(html).toContain('aria-label="Copy referral code"')
    expect(html).toMatch(/<button[^>]*>Copy invite link<\/button>/)
    expect(html).toMatch(/<button[^>]*>Share invite<\/button>/)
    expect(html).toContain('https://wa.me/?text=')
    expect(html).toContain('first paid connection and reveal')
    expect(html).toContain('up to 5 referral rewards a month')
    expect(html).toContain('2 of 5')
    expect(html).toMatch(/Friends who joined<\/dt><dd>3</)
    expect(html).toMatch(/Waiting for their first paid connection<\/dt><dd>1</)
    expect(html).toMatch(/Rewards earned<\/dt><dd>2</)
    expect(html).not.toContain('Joined after the monthly limit')
    expect(html).not.toContain('reached this month')
    expect(html).toContain('Invite link copied.')
  })
  it('reads PAN lock from each item of the /mine list and says when the monthly limit is reached',()=>{
    const locked=creditWallet([{...credit('a','available',null),can_use_credits:false,verification_required_reason:'Verify your PAN to use your free connection.',usable:false}])
    expect(locked).toMatchObject({canUse:false,reason:'Verify your PAN to use your free connection.'})
    expect(creditWallet({can_use_credits:true,credits:[credit('a','available',null)],available_count:1}).canUse).toBe(true)
    expect(view({referral:{...on,rewards_this_month:5,monthly_limit_reached:true}})).toContain('reached this month')
  })
  it('describes each credit state in plain words',()=>{
    expect(creditStatus(credit('a','available','2026-12-01T00:00:00Z'),true,now).text).toBe('Expired')
    expect(creditStatus(credit('a','reserved',null),true,now).text).toBe('Held for a booking you are paying for')
    expect(creditTitle({id:'x',status:'available',label:'Platform connection fee waived',kind:'something_new'})).toBe('Platform connection fee waived')
  })
  it('asks signed-out visitors to sign in and tells other roles it is for customers',()=>{
    expect(renderToStaticMarkup(<FreeTrips user={null} onNavigate={()=>{}} onSignIn={()=>{}}/>)).toContain('Sign in to see your free connections')
    expect(renderToStaticMarkup(<FreeTrips user={{id:'p',full_name:'Fleet owner',roles:['provider']}} onNavigate={()=>{}} onSignIn={()=>{}}/>)).toContain('available to customer accounts')
  })
})

describe('admin provider-failure credit',()=>{
  const selection={id:'sel-1',booking_id:'booking-12345678',status:'paid',contact_revealed_at:'2026-12-01T00:00:00Z'} as Selection
  it('needs a reason and a separate confirmation before issuing a credit',()=>{
    const html=renderToStaticMarkup(<FailureConfirmation item={selection}/>)
    expect(html).toContain('Provider-failure evidence and review reason')
    expect(html).toMatch(/<button type="button" disabled="">Give customer a free connection \(provider failure\)…<\/button>/)
    expect(html).not.toContain('Confirm provider failure and issue one credit')
    const confirming=renderToStaticMarkup(<FailureConfirmation item={selection} initialConfirming/>)
    expect(confirming).toContain('cannot be undone')
    expect(confirming).toMatch(/<button[^>]*>Cancel<\/button>/)
  })
  it('is only offered after a paid connection whose contact was revealed',()=>{
    expect(renderToStaticMarkup(<FailureConfirmation item={{...selection,contact_revealed_at:null}}/>)).toBe('')
    expect(renderToStaticMarkup(<FailureConfirmation item={{...selection,status:'pending'}}/>)).toBe('')
  })
})

import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {expect,it} from 'vitest'
import AccountSecurity from './AccountSecurity'
import AdminCodeStep,{needsCode,sixDigits} from './AdminCodeStep'
import {SetupSteps,TwoStepOverview} from './AdminTwoStep'

const status={available:true,required:false,enabled:false,recovery_codes_left:0}
const overview=(change:object)=>renderToStaticMarkup(<TwoStepOverview status={{...status,...change}} busy={false} error="" onStart={()=>{}} onDisable={()=>{}}/>)

it('offers two-step login to signed-in administrators only',()=>{
  expect(renderToStaticMarkup(<AccountSecurity close={()=>{}} signedIn admin/>)).toContain('Two-step login')
  expect(renderToStaticMarkup(<AccountSecurity close={()=>{}} signedIn/>)).not.toContain('Two-step login')
  expect(renderToStaticMarkup(<AccountSecurity close={()=>{}} admin/>)).not.toContain('Two-step login')
})
it('tells an ordinary sign-in apart from one that needs a code',()=>{
  expect(needsCode({status:'mfa_required',challenge:'x'})).toBe(true)
  expect(needsCode({access_token:'x',user:{id:'1',full_name:'Fictional',roles:['customer']}})).toBe(false)
})
it('asks for a 6-digit code that phones can fill in, with a recovery option',()=>{
  const html=renderToStaticMarkup(<AdminCodeStep challenge="x" signedIn={()=>{}} restart={()=>{}}/>)
  expect(html).toContain('autoComplete="one-time-code"')
  expect(html).toContain('Use a recovery code')
})
it('shows the key and every recovery code, and waits until they are saved',()=>{
  const html=renderToStaticMarkup(<SetupSteps setup={{setup_key:'ABCD EFGH',app_link:'otpauth://totp/x',recovery_codes:['AAAA-1','BBBB-2']}} busy={false} error="" onEnable={()=>{}}/>)
  for(const text of ['ABCD EFGH','AAAA-1','BBBB-2','I have saved my recovery codes','signed out everywhere'])expect(html).toContain(text)
  expect(html).toMatch(/<button(?=[^>]*class="auth-submit")(?=[^>]*disabled)/)
})
it('accepts a code pasted the way authenticator apps show it',()=>{
  expect(sixDigits('123 456')).toBe('123456')
  expect(sixDigits('12a34567')).toBe('123456')
  // A length limit on the field would cut “123 456” short before the space is removed.
  expect(renderToStaticMarkup(<AdminCodeStep challenge="x" signedIn={()=>{}} restart={()=>{}}/>)).not.toContain('maxLength="6"')
})
it('links a problem to the fields it is about',()=>{
  const html=renderToStaticMarkup(<TwoStepOverview status={{...status,enabled:true}} busy={false} error="That code is wrong." onStart={()=>{}} onDisable={()=>{}}/>)
  const id=html.match(/<div id="([^"]+)" class="form-error"/)?.[1]
  expect(id).toBeTruthy()
  expect(html.split(`aria-describedby="${id}"`)).toHaveLength(3)
})
it('explains each state honestly',()=>{
  expect(overview({available:false})).toContain('not configured on the server')
  expect(overview({required:true})).toContain('Set this up to use admin tools')
  const on=overview({enabled:true,recovery_codes_left:7})
  expect(on).toContain('7 of 10 recovery codes left')
  expect(on).toContain('Turn off two-step login')
})

import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import jsQR from 'jsqr'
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
/** Reads the drawn QR code back the way a phone camera would. */
function scan(html:string):string|undefined{
  const svg=html.match(/<svg(?=[^>]*class="setup-qr")[^>]*viewBox="0 0 (\d+) \1".*?<\/svg>/)
  if(!svg)return undefined
  const size=Number(svg[1]),scale=4,side=size*scale,pixels=new Uint8ClampedArray(side*side*4).fill(255)
  const dark=[...svg[0].matchAll(/<path fill="#000000" d="([^"]+)"/g)].at(-1)?.[1]||''
  for(const [,x,y,width] of dark.matchAll(/M(\d+)[ ,](\d+) ?h(\d+)v1H\d+z/g)){
    for(let row=0;row<scale;row++)for(let col=0;col<Number(width)*scale;col++)pixels.fill(0,((Number(y)*scale+row)*side+Number(x)*scale+col)*4,((Number(y)*scale+row)*side+Number(x)*scale+col)*4+3)
  }
  return jsQR(pixels,side,side)?.data
}
it('draws a QR code that scans to exactly the setup link',()=>{
  const link='otpauth://totp/TransivoX:fictional.admin%2Btest@example.com?secret=ABCDEFGHIJKLMNOPQRSTUVWXYZ234567&issuer=TransivoX'
  const html=renderToStaticMarkup(<SetupSteps setup={{setup_key:'ABCD EFGH',app_link:link,recovery_codes:['AAAA-1']}} busy={false} error="" onEnable={()=>{}}/>)
  expect(scan(html)).toBe(link)
  expect(html).toContain('QR code for your authenticator app')
  // Opening an app only works on the phone itself, so the link is marked for touch devices.
  expect(html).toMatch(/<div class="step-actions on-phone"><a href="otpauth:/)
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

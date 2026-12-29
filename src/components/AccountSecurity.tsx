import React,{useState} from 'react'
import {X} from 'lucide-react'
import {apiFetch,publicFetch} from '../lib/api'
import {useDialog} from '../lib/useDialog'
import AdminPassword from './AdminPassword'
import AdminTwoStep from './AdminTwoStep'
import PhoneVerification from './PhoneVerification'
import FormatHint from './FormatHint'
import {FORMATS} from '../lib/field-formats'

export type AccountMode='request-reset'|'reset'|'verify'|'mobile'|'two-step'|'password'
type Mode=AccountMode
/** The app reloads the signed-in account when this dialog closes, so nobody needs to sign in again. */
export const emailVerifiedMessage=(signedIn:boolean)=>signedIn?'Email verified. Your account is updated; you can close this window.':'Email verified. Sign in to continue.'
export default function AccountSecurity({close,initialEmail='',initialMode='request-reset',initialToken='',initialCode='',signedIn=false,verifiedEmail=null,admin=false,onSignedOut=()=>{}}:{close:()=>void;initialEmail?:string;initialMode?:Mode;initialToken?:string;initialCode?:string;signedIn?:boolean;verifiedEmail?:string|null;admin?:boolean;onSignedOut?:(message:string)=>void}){
  const dialog=useDialog(close)
  const [mode,setMode]=useState<Mode>(signedIn&&admin&&initialMode==='request-reset'?'password':initialMode)
  const [email,setEmail]=useState(initialEmail),[token,setToken]=useState(initialToken),[password,setPassword]=useState(''),[code,setCode]=useState(initialCode)
  const [busy,setBusy]=useState(false),[message,setMessage]=useState(''),[error,setError]=useState('')
  const [mobile,setMobile]=useState('')
  const [phoneRevision,setPhoneRevision]=useState(0)
  // The server deliberately answers the same way for every address, so a verified account would otherwise get no email and no explanation.
  const alreadyVerified=mode==='verify'&&signedIn&&Boolean(verifiedEmail)&&email.trim().toLowerCase()===verifiedEmail?.toLowerCase()
  async function perform(path:string,body:object,success:string){
    setBusy(true);setError('');setMessage('')
    try{await publicFetch(path,{method:'POST',body:JSON.stringify(body)});setMessage(success);return true}
    catch(problem){setError(problem instanceof Error?problem.message:'Account service unavailable.');return false}
    finally{setBusy(false)}
  }
  async function submit(event:React.FormEvent){
    event.preventDefault()
    if(mode==='mobile'){
      if(!signedIn)return
      setBusy(true);setError('');setMessage('')
      try{const result=await apiFetch<{updated:boolean;mobile_verified:boolean}>('/auth/mobile',{method:'PATCH',body:JSON.stringify({mobile,password})});if(result.updated!==true)throw new Error('The server did not confirm the contact update.');setPassword('');setPhoneRevision(value=>value+1);setMessage(result.mobile_verified===true?'Trip contact saved. Existing phone verification retained.':'Trip contact updated. The mobile number is not verified.')}
      catch(problem){setError(problem instanceof Error?problem.message:'Account service unavailable.')}
      finally{setBusy(false)}
    }else if(mode==='request-reset'){
      if(await perform('/auth/password-reset/request',{email},'If your account is eligible and delivery is available, check your inbox. Delivery is not confirmed.'))setMode('reset')
    }else if(mode==='reset'){
      if(await perform('/auth/password-reset/confirm',{email,token,password},'Password updated. Previous sessions are invalidated. Sign in again.')){setToken('');setPassword('')}
    }else if(await perform('/auth/verify-email',{email,code},emailVerifiedMessage(signedIn)))setCode('')
  }
  function switchMode(next:Mode){setMode(next);setToken('');setPassword('');setCode('');setError('');setMessage('')}
  return <div className="overlay"><div ref={dialog} className="modal auth-modal" role="dialog" aria-modal="true" aria-labelledby="account-security-title" tabIndex={-1}>
    <button className="modal-close" onClick={close} aria-label="Close account help"><X/></button>
    <div className="wizard-head"><small>ACCOUNT SECURITY</small><h2 id="account-security-title">{mode==='two-step'?'Two-step login':mode==='password'?'Change password':'Account recovery & verification'}</h2><p>{mode==='two-step'?'Protect your administrator account with a second step at sign-in.':mode==='password'?'Set a new password for your administrator account.':'Recover access, verify your email or update your trip contact.'}</p></div>
    <div className="auth-tabs">{/* The recovery email refuses administrators, so they change the password here instead. */}
      {signedIn&&admin?<button disabled={busy} onClick={()=>switchMode('password')}>Change password</button>:<button disabled={busy} onClick={()=>switchMode('request-reset')}>Recover password</button>}<button disabled={busy} onClick={()=>switchMode('verify')}>{signedIn?'Verify email or phone':'Verify email'}</button>{signedIn&&<button disabled={busy} onClick={()=>switchMode('mobile')}>Trip contact</button>}{signedIn&&admin&&<button disabled={busy} onClick={()=>switchMode('two-step')}>Two-step login</button>}</div>
    {mode==='two-step'&&signedIn&&admin?<AdminTwoStep onSignedOut={onSignedOut}/>:mode==='password'&&signedIn&&admin?<AdminPassword onSignedOut={onSignedOut}/>:<form className="auth-form" onSubmit={submit}>
      {mode!=='mobile'&&<label>Email address<input type="email" required maxLength={254} value={email} onChange={event=>setEmail(event.target.value)}/></label>}
      {mode==='mobile'&&signedIn&&<><label>Mobile for trip OTP<input type="tel" required pattern="\+?[0-9]{10,15}" maxLength={16} aria-describedby="otp-mobile-format" value={mobile} onChange={event=>setMobile(event.target.value)}/><FormatHint id="otp-mobile-format" format={FORMATS.otpMobile} value={mobile}/></label><label>Current password<input type="password" autoComplete="current-password" required maxLength={72} value={password} onChange={event=>setPassword(event.target.value)}/></label></>}
      {mode==='mobile'&&!signedIn&&<p role="alert">Sign in before changing your trip contact.</p>}
      {mode==='reset'&&<><label>Password reset token<input type="password" name="token" autoComplete="off" required minLength={32} maxLength={128} value={token} onChange={event=>setToken(event.target.value)}/></label><label>New password<input aria-describedby="account-password-requirements" type="password" autoComplete="new-password" required minLength={10} maxLength={72} value={password} onChange={event=>setPassword(event.target.value)}/></label><small id="account-password-requirements">10–72 characters, including uppercase, lowercase and a number.</small></>}
      {alreadyVerified&&<p role="status">Your email {verifiedEmail} is already verified, so no code is needed. To verify a different address, type it above.</p>}
      {mode==='verify'&&!alreadyVerified&&<><button type="button" disabled={busy||!email} onClick={()=>void perform('/auth/verification/resend',{email},'If eligible and delivery is available, check your email for a new code. Delivery is not confirmed.')}>Request verification email</button><label>Email verification code<input inputMode="numeric" autoComplete="one-time-code" required pattern="[0-9]{6}" maxLength={6} value={code} onChange={event=>setCode(event.target.value.replace(/\D/g,''))}/></label></>}
      {error&&<div className="form-error" role="alert">{error}</div>}{message&&<p role="status">{message}</p>}
      {!alreadyVerified&&<button className="auth-submit" disabled={busy||(mode==='mobile'&&!signedIn)}>{busy?'Please wait…':mode==='mobile'?'Save trip contact':mode==='request-reset'?'Request recovery email':mode==='reset'?'Set new password':'Verify email code'}</button>}
      {mode==='reset'&&<button type="button" disabled={busy} onClick={()=>switchMode('request-reset')}>Request another recovery email</button>}
    </form>}
    {mode==='mobile'&&signedIn&&<PhoneVerification key={phoneRevision}/>}
    {mode==='verify'&&signedIn&&<div className="verify-alternative"><p><b>Or verify your phone by SMS.</b> One verified email or phone is enough to publish requirements.</p><PhoneVerification key={phoneRevision}/></div>}
  </div></div>
}

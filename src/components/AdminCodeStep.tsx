import React,{useEffect,useId,useRef,useState} from 'react'
import {ApiError,saveSession,sessionFetch,type CurrentUser} from '../lib/api'
import './AdminTwoStep.css'

export type SignInResult={access_token:string;user:CurrentUser}|{status:'mfa_required';challenge:string}
export const needsCode=(result:SignInResult):result is {status:'mfa_required';challenge:string}=>'status' in result&&result.status==='mfa_required'
/** Apps show codes as “123 456”, so spaces are dropped before the length is limited. */
export const sixDigits=(value:string)=>value.replace(/\D/g,'').slice(0,6)

/** Second step of an administrator's sign-in. Nobody else is asked for it. */
export default function AdminCodeStep({challenge,signedIn,restart}:{challenge:string;signedIn:(user:CurrentUser)=>void;restart:(message:string)=>void}){
  const [code,setCode]=useState(''),[recovery,setRecovery]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('')
  const field=useRef<HTMLInputElement>(null),errorId=useId()
  const described=error?errorId:undefined
  useEffect(()=>{field.current?.focus()},[recovery])
  async function submit(event:React.FormEvent){
    event.preventDefault();if(busy)return
    setBusy(true);setError('')
    try{
      const session=await sessionFetch<{access_token:string;user:CurrentUser}>('mfa/verify',{method:'POST',body:JSON.stringify({challenge,code:code.trim()})})
      saveSession(session);signedIn(session.user)
    }catch(problem){
      if(problem instanceof ApiError&&problem.status===401){restart(problem.message);return}
      // App codes expire within seconds; a long recovery code is kept so a typing mistake can be corrected.
      if(!recovery)setCode('')
      setError(problem instanceof Error?problem.message:'Unable to continue. Please try again.');field.current?.focus()
    }finally{setBusy(false)}
  }
  return <form className="auth-form code-step" onSubmit={submit}>
    <p>{recovery?'Enter one of the recovery codes you saved. Each code works once.':'Enter the 6-digit code from your authenticator app.'}</p>
    {recovery
      ?<label key="recovery">Recovery code<input ref={field} aria-describedby={described} required minLength={16} maxLength={40} autoComplete="off" autoCapitalize="characters" spellCheck={false} value={code} onChange={event=>setCode(event.target.value)} placeholder="XXXX-XXXX-XXXX-XXXX"/></label>
      :<label key="app">Authenticator code<input ref={field} aria-describedby={described} required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" value={code} onChange={event=>setCode(sixDigits(event.target.value))}/></label>}
    {error&&<div id={errorId} className="form-error" role="alert">{error}</div>}
    <button className="auth-submit" disabled={busy}>{busy?'Please wait…':'Continue'}</button>
    <button type="button" className="password-toggle" disabled={busy} onClick={()=>{setRecovery(value=>!value);setCode('');setError('')}}>{recovery?'Use my authenticator app':'Use a recovery code'}</button>
    <button type="button" className="password-toggle" disabled={busy} onClick={()=>restart('')}>Back to sign in</button>
  </form>
}

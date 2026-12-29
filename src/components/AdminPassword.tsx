import React,{useCallback,useEffect,useId,useRef,useState} from 'react'
import {apiFetch} from '../lib/api'
import type {TwoStepStatus} from './AdminTwoStep'
import './AdminTwoStep.css'

export type PasswordChange={current_password:string;new_password:string;code:string}
const RULES='14–72 characters, including uppercase, lowercase, a number and a special character such as - or !'
const problemText=(problem:unknown)=>problem instanceof Error?problem.message:'The password could not be changed. Try again.'

/** Same rules as the server, which checks them again. */
export function passwordProblem(current:string,next:string,again:string):string{
  if(next.length<14||next.length>72||!/\p{Ll}/u.test(next)||!/\p{Lu}/u.test(next)||!/\d/.test(next)||!/[^\p{L}\p{N}]/u.test(next))return `Use ${RULES}.`
  if(next===current)return 'Choose a new password that is different from the current one.'
  if(next!==again)return 'The two new passwords do not match.'
  return ''
}

export function PasswordForm({twoStep,busy,error,onChange}:{twoStep:boolean;busy:boolean;error:string;onChange:(change:PasswordChange)=>void}){
  const [current,setCurrent]=useState(''),[next,setNext]=useState(''),[again,setAgain]=useState(''),[code,setCode]=useState(''),[problem,setProblem]=useState('')
  const errorId=useId(),rulesId=useId(),shown=problem||error,described=shown?errorId:undefined
  function submit(event:React.FormEvent){
    event.preventDefault();if(busy)return
    const found=passwordProblem(current,next,again)
    setProblem(found)
    if(!found)onChange({current_password:current,new_password:next,code:code.trim()})
  }
  return <form className="two-step auth-form" onSubmit={submit}>
    <p>Changing it signs you out everywhere, including other people who use this login.</p>
    <label>Current password<input aria-describedby={described} type="password" autoComplete="current-password" required maxLength={72} value={current} onChange={event=>setCurrent(event.target.value)}/></label>
    <label>New password<input aria-describedby={rulesId} type="password" autoComplete="new-password" required maxLength={72} value={next} onChange={event=>setNext(event.target.value)}/></label>
    <small id={rulesId}>{RULES}.</small>
    <label>Type the new password again<input type="password" autoComplete="new-password" required maxLength={72} value={again} onChange={event=>setAgain(event.target.value)}/></label>
    {twoStep&&<label>Authenticator or recovery code<input aria-describedby={described} required minLength={6} maxLength={40} autoComplete="one-time-code" autoCapitalize="characters" spellCheck={false} value={code} onChange={event=>setCode(event.target.value)}/></label>}
    {shown&&<div id={errorId} className="form-error" role="alert">{shown}</div>}
    <button className="auth-submit" disabled={busy}>{busy?'Please wait…':'Change my password'}</button>
  </form>
}

export default function AdminPassword({onSignedOut}:{onSignedOut:(message:string)=>void}){
  const [status,setStatus]=useState<TwoStepStatus|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('')
  const panel=useRef<HTMLDivElement>(null)
  // The form must know whether to ask for a code.
  const load=useCallback(()=>{setError('');apiFetch<TwoStepStatus>('/auth/mfa').then(setStatus).catch(problem=>setError(problemText(problem)))},[])
  useEffect(load,[load])
  async function change(body:PasswordChange){
    setBusy(true);setError('')
    try{await apiFetch('/auth/admin-password',{method:'POST',body:JSON.stringify(body)});onSignedOut('Password changed. Sign in again with your new password.')}
    catch(problem){setError(problemText(problem));if(document.activeElement===document.body)panel.current?.focus()}
    finally{setBusy(false)}
  }
  return <div ref={panel} className="two-step-panel" role="group" aria-label="Change password" tabIndex={-1}>{status
    ?<PasswordForm twoStep={status.enabled} busy={busy} error={error} onChange={body=>void change(body)}/>
    :<div className="two-step">{error?<><div className="form-error" role="alert">{error}</div><div className="step-actions"><button type="button" onClick={()=>{panel.current?.focus();load()}}>Try again</button></div></>:<p role="status">Loading…</p>}</div>}</div>
}

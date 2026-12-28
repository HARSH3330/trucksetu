import React,{useCallback,useEffect,useId,useRef,useState} from 'react'
import {QRCodeSVG} from 'qrcode.react'
import {apiFetch} from '../lib/api'
import {sixDigits} from './AdminCodeStep'
import './AdminTwoStep.css'

export type TwoStepStatus={available:boolean;required:boolean;enabled:boolean;recovery_codes_left:number}
export type TwoStepSetup={setup_key:string;app_link:string;recovery_codes:string[]}
const problemText=(problem:unknown)=>problem instanceof Error?problem.message:'Two-step login is unavailable. Try again.'

export function SetupSteps({setup,busy,error,onEnable}:{setup:TwoStepSetup;busy:boolean;error:string;onEnable:(code:string)=>void}){
  const [saved,setSaved]=useState(false),[code,setCode]=useState(''),[copied,setCopied]=useState('')
  const errorId=useId()
  async function copy(){
    try{await navigator.clipboard.writeText(setup.recovery_codes.join('\n'));setCopied('Recovery codes copied.')}
    catch{setCopied('Copying is blocked in this browser. Write the codes down.')}
  }
  return <form className="two-step auth-form" onSubmit={event=>{event.preventDefault();if(!busy)onEnable(code)}}>
    <ol>
      <li><p><b>Add TransivoX to your authenticator app.</b> In the app, choose “Scan a QR code” and point your phone at this one.</p><QRCodeSVG className="setup-qr" value={setup.app_link} size={208} marginSize={4} level="M" title="QR code for your authenticator app"/><div className="step-actions on-phone"><a href={setup.app_link}>Open in an authenticator app</a></div><small>Can’t scan it? Choose “Enter a setup key”, copy this key exactly, and pick “Time based”.</small><code>{setup.setup_key}</code></li>
      <li><p><b>Save these recovery codes somewhere safe, away from your phone.</b> Each one signs you in once if you lose your phone. They are not shown again.</p><ul className="recovery-codes" aria-label="Recovery codes">{setup.recovery_codes.map(item=><li key={item}>{item}</li>)}</ul><div className="step-actions"><button type="button" onClick={()=>void copy()}>Copy codes</button></div><p role="status">{copied}</p><label className="saved-codes"><input type="checkbox" required checked={saved} onChange={event=>setSaved(event.target.checked)}/><span>I have saved my recovery codes</span></label></li>
      <li><label>Enter the 6-digit code your app shows now<input aria-describedby={error?errorId:undefined} required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" value={code} onChange={event=>setCode(sixDigits(event.target.value))}/></label><small>If your codes are refused, set your phone’s date and time to automatic. Then close this window and start again with a new QR code.</small></li>
    </ol>
    {error&&<div id={errorId} className="form-error" role="alert">{error}</div>}
    <button className="auth-submit" disabled={busy||!saved}>{busy?'Please wait…':'Turn on two-step login'}</button>
    <small>You will be signed out everywhere and asked to sign in again with a code.</small>
  </form>
}

export function TwoStepOverview({status,busy,error,onStart,onDisable}:{status:TwoStepStatus;busy:boolean;error:string;onStart:(password:string)=>void;onDisable:(password:string,code:string)=>void}){
  const [password,setPassword]=useState(''),[code,setCode]=useState('')
  const errorId=useId(),described=error?errorId:undefined
  if(!status.available)return <p className="two-step" role="alert">Two-step login is not configured on the server yet, so it cannot be set up.</p>
  return <form className="two-step auth-form" onSubmit={event=>{event.preventDefault();if(busy)return;if(status.enabled)onDisable(password,code);else onStart(password)}}>
    {status.enabled
      ?<><p role="status"><b>Two-step login is on.</b> {status.recovery_codes_left} of 10 recovery codes left.</p><p>To use a different phone or get new recovery codes, turn it off here and set it up again.{status.required?' You cannot use admin tools until it is back on.':''}</p></>
      :<p>{status.required?<b>Set this up to use admin tools. </b>:null}After your password, you will enter a code from an authenticator app such as Google Authenticator or Microsoft Authenticator.</p>}
    <label>Current password<input aria-describedby={described} type="password" autoComplete="current-password" required maxLength={72} value={password} onChange={event=>setPassword(event.target.value)}/></label>
    {status.enabled&&<label>Authenticator or recovery code<input aria-describedby={described} required minLength={6} maxLength={40} autoComplete="one-time-code" autoCapitalize="characters" spellCheck={false} value={code} onChange={event=>setCode(event.target.value)}/></label>}
    {error&&<div id={errorId} className="form-error" role="alert">{error}</div>}
    <button className="auth-submit" disabled={busy}>{busy?'Please wait…':status.enabled?'Turn off two-step login':'Set up two-step login'}</button>
    {status.enabled&&<small>Turning it off signs you out everywhere.</small>}
  </form>
}

export default function AdminTwoStep({onSignedOut}:{onSignedOut:(message:string)=>void}){
  const [status,setStatus]=useState<TwoStepStatus|null>(null),[setup,setSetup]=useState<TwoStepSetup|null>(null)
  const [busy,setBusy]=useState(false),[error,setError]=useState('')
  // Each step replaces the last one, so focus moves to this wrapper instead of dropping out of the dialog.
  const panel=useRef<HTMLDivElement>(null)
  const load=useCallback(()=>{setError('');apiFetch<TwoStepStatus>('/auth/mfa').then(setStatus).catch(problem=>setError(problemText(problem)))},[])
  useEffect(load,[load])
  async function run(action:()=>Promise<void>){
    setBusy(true);setError('')
    try{await action()}catch(problem){setError(problemText(problem));if(document.activeElement===document.body)panel.current?.focus()}finally{setBusy(false)}
  }
  const send=<T,>(path:string,body:object)=>apiFetch<T>('/auth/mfa/'+path,{method:'POST',body:JSON.stringify(body)})
  const show=(content:React.ReactNode)=><div ref={panel} className="two-step-panel" role="group" aria-label="Two-step login" tabIndex={-1}>{content}</div>
  if(setup)return show(<SetupSteps setup={setup} busy={busy} error={error} onEnable={code=>void run(async()=>{await send('enable',{code});onSignedOut('Two-step login is on. Sign in again with your password and a code.')})}/>)
  if(!status)return show(<div className="two-step">{error?<><div className="form-error" role="alert">{error}</div><div className="step-actions"><button type="button" onClick={()=>{panel.current?.focus();load()}}>Try again</button></div></>:<p role="status">Checking two-step login…</p>}</div>)
  return show(<TwoStepOverview status={status} busy={busy} error={error} onStart={password=>void run(async()=>{setSetup(await send<TwoStepSetup>('setup',{password}));panel.current?.focus()})} onDisable={(password,code)=>void run(async()=>{await send('disable',{password,code});onSignedOut('Two-step login is off. Sign in again with your password.')})}/>)
}

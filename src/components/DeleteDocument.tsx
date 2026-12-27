import {useId,useState} from 'react'
import {Trash2} from 'lucide-react'
import {apiFetch} from '../lib/api'
import './DeleteDocument.css'

const MIN_REASON=10

type FormProps={label:string;warning:string;reason:string;busy:boolean;error:string;onReason:(value:string)=>void;onConfirm:()=>void;onCancel:()=>void}
export function DeleteDocumentForm({label,warning,reason,busy,error,onReason,onConfirm,onCancel}:FormProps){
  const id=useId()
  return <div className="delete-document-form" role="group" aria-label={`Delete ${label}`} onKeyDown={event=>{if(event.key==='Escape'&&!busy)onCancel()}}>
    <p id={`${id}-warning`}>{warning} The file leaves this list; a record of the deletion is kept.</p>
    <label>Reason for deleting (at least {MIN_REASON} characters)<textarea autoFocus aria-describedby={`${id}-warning`} maxLength={2000} disabled={busy} value={reason} onChange={event=>onReason(event.target.value)}/></label>
    {error&&<p role="alert">{error}</p>}
    <div><button type="button" className="danger" disabled={busy||reason.trim().length<MIN_REASON} onClick={onConfirm}>{busy?'Deleting…':`Delete ${label}`}</button><button type="button" disabled={busy} onClick={onCancel}>Keep document</button></div>
  </div>
}

/** Admin-only delete for one submitted identity document; the server enforces the role and records the reason. */
export default function DeleteDocument({label,path,warning,disabled=false,onDeleted}:{label:string;path:string;warning:string;disabled?:boolean;onDeleted:()=>void|Promise<void>}){
  const [open,setOpen]=useState(false),[reason,setReason]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('')
  async function confirm(){
    setBusy(true);setError('')
    try{await apiFetch(path,{method:'POST',body:JSON.stringify({reason:reason.trim()})})}
    catch(problem){setError(problem instanceof Error?problem.message:'Document could not be deleted.');setBusy(false);return}
    setBusy(false);setOpen(false);setReason('')
    await onDeleted()
  }
  return <><button type="button" className="delete-document" aria-label={`Delete ${label}`} aria-expanded={open} disabled={disabled||busy} onClick={()=>setOpen(!open)}><Trash2 aria-hidden/> Delete</button>
    {open&&<DeleteDocumentForm label={label} warning={warning} reason={reason} busy={busy} error={error} onReason={setReason} onConfirm={()=>void confirm()} onCancel={()=>{setOpen(false);setError('')}}/>}</>
}

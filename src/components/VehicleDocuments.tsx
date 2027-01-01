import {useEffect,useRef,useState} from 'react'
import {apiFetch,ApiError} from '../lib/api'
import {VEHICLE_DOCUMENT_KINDS,paperExpired,vehicleDocumentLabel} from '../lib/truck-progress'
import {kycStatusLabel} from '../lib/kyc-requirements'
import {documentDecisionReason} from '../lib/vehicle-review'

type Document={id:string;type:string;filename:string;status:string;expires_on:string;review_reason:string|null}
type Pending={document_type:string;filename:string;content_type:string;storage_key:string;expires_on:string}
export default function VehicleDocuments({vehicleId,admin=false,onChanged}:{vehicleId:string;admin?:boolean;onChanged?:(message:string)=>void}){
  const [items,setItems]=useState<Document[]>([]),[state,setState]=useState('loading'),[message,setMessage]=useState('')
  const [kind,setKind]=useState('rc'),[file,setFile]=useState<File|null>(null),[expiry,setExpiry]=useState('')
  const [pending,setPending]=useState<Pending|null>(null),[formKey,setFormKey]=useState(0),[busy,setBusy]=useState(false),[reason,setReason]=useState(''),[reasonError,setReasonError]=useState('')
  const reasonInput=useRef<HTMLTextAreaElement>(null)
  const expiryInput=useRef<HTMLInputElement>(null)
  const path=`/carrier-vehicles/${vehicleId}`
  async function load(){setState('loading');try{setItems(await apiFetch<Document[]>(`${path}/documents`));setState('ready')}catch(error){setState(error instanceof ApiError&&[401,403,404].includes(error.status)?'forbidden':'error')}}
  useEffect(()=>{void load()},[vehicleId])
  async function complete(payload:Pending){
    try{await apiFetch(`${path}/documents`,{method:'POST',body:JSON.stringify(payload)});const saved=admin?'File uploaded and passed the safety check. The truck is now in the pending queue: accept the file, then approve the truck.':'File uploaded and passed the safety check. It is now waiting for review.';setPending(null);setFile(null);setExpiry('');setFormKey(value=>value+1);setMessage(saved);await load();onChanged?.(saved)}
    catch(error){if(error instanceof ApiError&&error.status===409&&error.message.includes('scan')){setPending(payload);setMessage('Upload received. We are still running a safety check on the file; select Check again in a minute.')}else setMessage(error instanceof Error?error.message:'Upload could not be saved')}
  }
  async function upload(event:React.FormEvent){
    event.preventDefault();if(!file||busy)return
    if(file.size<=0||file.size>10*1024*1024||!['application/pdf','image/jpeg','image/png'].includes(file.type)){setMessage('Choose a PDF, JPEG or PNG between 1 byte and 10 MB.');return}
    setBusy(true)
    try{const prepared=await apiFetch<{upload_url:string;storage_key:string}>(`${path}/uploads`,{method:'POST',body:JSON.stringify({document_type:kind,filename:file.name,content_type:file.type})});const response=await fetch(prepared.upload_url,{method:'PUT',headers:{'Content-Type':file.type,'x-amz-server-side-encryption':'AES256'},body:file});if(!response.ok)throw new Error('Private upload failed.');await complete({document_type:kind,filename:file.name,content_type:file.type,storage_key:prepared.storage_key,expires_on:expiry})}
    catch(error){setMessage(error instanceof Error?error.message:'Upload unavailable')}
    finally{setBusy(false)}
  }
  function decisionReason(decision:'accepted'|'rejected'|'removed'){
    const value=documentDecisionReason(decision,reason)
    setReasonError(value?'':`Write why you are ${decision==='removed'?'removing':'rejecting'} this file (at least 10 characters), then select the button again.`)
    if(!value)reasonInput.current?.focus()
    return value
  }
  async function action(document:Document,status?:'accepted'|'rejected'){
    const decided=status?decisionReason(status):null
    if(status&&!decided)return
    setBusy(true);setMessage('')
    try{
      if(status){await apiFetch(`/admin${path}/${'documents'}/${document.id}/review`,{method:'POST',body:JSON.stringify({status,reason:decided})});const saved=`${vehicleDocumentLabel(document.type)} ${status} and audit logged.`;setReason('');setMessage(saved);await load();onChanged?.(saved)}
      else{const result=await apiFetch<{download_url:string}>(`${path}/documents/${document.id}/download`);window.open(result.download_url,'_blank','noopener,noreferrer')}
    }catch(error){setMessage(error instanceof Error?error.message:'Document action failed')}
    finally{setBusy(false)}
  }
  async function remove(document:Document){
    const decided=decisionReason('removed')
    if(!decided)return
    if(!window.confirm(`Remove ${vehicleDocumentLabel(document.type)} (${document.filename})? An approved truck will be suspended until a new file is accepted. The file leaves this list; the audit record is kept.`))return
    setBusy(true);setMessage('')
    try{await apiFetch(`/admin${path}/documents/${document.id}/remove`,{method:'POST',body:JSON.stringify({reason:decided})});const saved=`${vehicleDocumentLabel(document.type)} removed and audit logged.`;setReason('');setMessage(saved);await load();onChanged?.(saved)}
    catch(error){setMessage(error instanceof Error?error.message:'Document could not be removed')}
    finally{setBusy(false)}
  }
  function renew(document:Document){setKind(document.type);setExpiry('');expiryInput.current?.focus()}
  return <section className="panel"><h3>{admin?'Private vehicle documents':'Truck documents'}</h3><p>{admin?'Each file passed an automatic safety check. Open each file, then accept it. Rejecting or removing a file needs a reason. To change a file, replace it or upload a new one below.':'Upload all five: RC, insurance, fitness certificate, pollution certificate and permit. Our team reviews each file; once all five are accepted the truck can take loads. When a paper expires, upload the renewed one here.'}</p>
    {state==='loading'&&<p role="status">Loading protected documents…</p>}{state==='error'&&<button onClick={load}>Retry documents</button>}{state==='forbidden'&&<p role="alert">Document access unavailable for this account.</p>}
    {message&&<p role="status">{message}</p>}
    {state==='ready'&&<><div className="document-list">{items.map(item=><article className="vehicle-paper" key={item.id}><div><b>{vehicleDocumentLabel(item.type)}: {item.filename}</b><small>{item.status==='uploaded'?'Waiting for review':kycStatusLabel(item.status)} · {paperExpired(item.expires_on)?<strong className="paper-expired">Expired {new Date(item.expires_on).toLocaleDateString('en-IN')}</strong>:<>expires {new Date(item.expires_on).toLocaleDateString('en-IN')}</>}</small>{item.review_reason&&<small>{item.review_reason}</small>}</div><div className="paper-actions"><button type="button" disabled={busy} onClick={()=>void action(item)}>View file</button>{(admin||(paperExpired(item.expires_on)&&item.status!=='rejected'))&&<button type="button" disabled={busy||Boolean(pending)} onClick={()=>renew(item)}>{admin?'Replace file':'Upload renewed file'}</button>}{admin&&<>{item.status==='uploaded'&&<button type="button" disabled={busy} onClick={()=>void action(item,'accepted')}>Accept document</button>}{item.status!=='rejected'&&<button type="button" disabled={busy} onClick={()=>void action(item,'rejected')}>Reject document</button>}<button type="button" disabled={busy} onClick={()=>void remove(item)}>Remove document</button></>}</div></article>)}{!items.length&&<p>No vehicle documents registered.</p>}</div>
    {admin&&items.length>0&&<label className="paper-reason">Reason (needed to reject or remove, optional when accepting)<textarea ref={reasonInput} aria-invalid={Boolean(reasonError)} maxLength={2000} value={reason} onChange={event=>{setReason(event.target.value);setReasonError('')}}/>{reasonError&&<span className="paper-expired" role="alert">{reasonError}</span>}</label>}<form className="fleet-form" key={formKey} onSubmit={upload}>{admin&&<p>Uploading replaces the current file of that type. The truck goes back to pending until the new file is accepted and the truck is approved again.</p>}<label>Document type<select disabled={busy||Boolean(pending)} value={kind} onChange={event=>setKind(event.target.value)}>{VEHICLE_DOCUMENT_KINDS.map(value=><option key={value} value={value}>{vehicleDocumentLabel(value)}</option>)}</select></label><label>Document expiry<input ref={expiryInput} type="date" required min={new Date().toISOString().slice(0,10)} value={expiry} disabled={busy||Boolean(pending)} onChange={event=>setExpiry(event.target.value)}/></label><label>File (PDF, JPEG or PNG, up to 10 MB)<input type="file" required accept=".pdf,.jpg,.jpeg,.png" disabled={busy||Boolean(pending)} onChange={event=>setFile(event.target.files?.[0]||null)}/></label><button disabled={busy||Boolean(pending)}>{busy?'Working…':'Upload document'}</button></form>
    {pending&&<button disabled={busy} onClick={async()=>{setBusy(true);try{await complete(pending)}finally{setBusy(false)}}}>Check again</button>}</>}
  </section>
}

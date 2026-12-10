import {useEffect,useState} from 'react'
import {apiFetch} from '../lib/api'
import type {Selection} from '../lib/demand-types'
import {money,stateLabel,connectionRefundMessage} from '../lib/demand-types'

/** Support's "truck owner failed to do the job" action: reason, then an explicit confirm step, then one platform-fee credit. */
export function FailureConfirmation({item,initialConfirming=false}:{item:Selection;initialConfirming?:boolean}){
  const [reason,setReason]=useState(''),[message,setMessage]=useState(''),[busy,setBusy]=useState(false),[confirming,setConfirming]=useState(initialConfirming)
  const done=message.startsWith('Provider failure recorded.')
  const ready=reason.trim().length>=10
  if(item.status!=='paid'||!item.contact_revealed_at)return null
  async function submit(){setBusy(true);try{await apiFetch(`/admin/demand-selections/${item.id}/provider-failure-credit`,{method:'POST',body:JSON.stringify({reason:reason.trim()})});setMessage('Provider failure recorded. One single-use platform-fee credit issued; no refund.');setConfirming(false)}catch(error){setMessage(error instanceof Error?error.message:'Unable to record failure')}finally{setBusy(false)}}
  return <div className="failure-credit">
    <label>Provider-failure evidence and review reason<textarea minLength={10} maxLength={1000} value={reason} disabled={busy||done} onChange={e=>{setReason(e.target.value);setConfirming(false)}}/></label>
    {!confirming?<button type="button" disabled={busy||!ready||done} onClick={()=>setConfirming(true)}>Give customer a free connection (provider failure)…</button>
      :<div role="group" aria-label="Confirm free connection for provider failure"><p>Issue one free connection to this customer for booking {item.booking_id.slice(0,8)}? This records a provider failure, cannot be undone and moves no money.</p><button type="button" disabled={busy||!ready||done} onClick={()=>void submit()}>{busy?'Issuing…':'Confirm provider failure and issue one credit'}</button><button type="button" className="secondary" disabled={busy} onClick={()=>setConfirming(false)}>Cancel</button></div>}
    {message&&<p role="status">{message}</p>}
  </div>
}

type Ledger={page:number;selections:Selection[];events:{id:string;selection_id:string|null;type:string;outcome:string;created_at:string}[]}
export default function ConnectionFeeReview(){
 const [ledger,setLedger]=useState<Ledger|null>(null),[error,setError]=useState(''),[page,setPage]=useState(1),[loading,setLoading]=useState(true)
 useEffect(()=>{let current=true;setLoading(true);setError('');apiFetch<Ledger>(`/admin/connection-fees?page=${page}`).then(value=>{if(current)setLedger(value)}).catch(()=>{if(current)setError('Connection-fee records are unavailable. Retry from the control centre.')}).finally(()=>{if(current)setLoading(false)});return()=>{current=false}},[page])
 return <section className="panel" aria-label="Connection-fee review"><h2>Connection-fee review</h2><p>Platform contact access only. Freight is settled directly. Pre-reveal cancellation records a full refund request. After reveal there is no ordinary refund. Confirm provider failure only after reviewing evidence; this issues one platform-fee credit and does not move money or waive freight.</p>{loading?<p role="status">Loading connection-fee records…</p>:error?<p role="alert">{error}</p>:ledger&&<><div className="connection-review-list">{ledger.selections.length?ledger.selections.map(item=><article key={item.id}><h3>Booking {item.booking_id.slice(0,8)}</h3><p>{money(item.fee.total,item.fee.currency)} · {item.contact_label}</p><p>{stateLabel(item.status)} · Payment: {item.payment_status.replaceAll('_',' ')} · Order: {item.order_state.replaceAll('_',' ')}</p>{item.refund&&<p>{connectionRefundMessage(item.refund.status,item.refund.amount,item.refund.currency)}</p>}<small>Selection {item.id}</small><FailureConfirmation item={item}/></article>):<p>No connection-fee selections on this page.</p>}</div><h3>Payment event outcomes</h3>{ledger.events.length?<ul>{ledger.events.map(event=><li key={event.id}>{event.type} · {event.outcome.replaceAll('_',' ')} · {event.selection_id?'Selection '+event.selection_id.slice(0,8):'Unmatched reference — review required'}</li>)}</ul>:<p>No recorded payment events on this page.</p>}<div className="fleet-tabs"><button disabled={page===1} onClick={()=>setPage(value=>value-1)}>Previous records</button><span>Page {page}</span><button disabled={ledger.selections.length<50&&ledger.events.length<50} onClick={()=>setPage(value=>value+1)}>Next records</button></div></>}</section>
}

import React,{useEffect,useRef,useState} from 'react'
import {apiFetch} from '../lib/api'
import type {Demand} from '../lib/demand-types'

export const cancelRequirementBody=(revealed:boolean)=>({reason:'Customer confirmed requirement cancellation',confirm_after_reveal:revealed})

/** Shown inside the requirement's own card, so the confirmation appears right where "Cancel requirement" was pressed. */
export default function CancelRequirementPanel({item,revealed,onCancelled,onClose}:{item:Demand;revealed:boolean;onCancelled:()=>void;onClose:()=>void}){
  const panel=useRef<HTMLElement>(null)
  const [accepted,setAccepted]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('')
  useEffect(()=>{panel.current?.scrollIntoView?.({block:'nearest'});panel.current?.focus()},[])
  async function confirm(){
    setBusy(true);setError('')
    try{await apiFetch(`/demands/${item.id}/cancel`,{method:'POST',body:JSON.stringify(cancelRequirementBody(revealed))});onCancelled()}
    catch(problem){setError(problem instanceof Error?problem.message:'Could not cancel this requirement. Try again.')}
    finally{setBusy(false)}
  }
  return <section ref={panel} tabIndex={-1} className="connection-panel" aria-label={`Cancel requirement ${item.pickup_city} to ${item.destination_city}`}>
    <h3>Cancel {item.pickup_city} → {item.destination_city}?</h3>
    <p>{revealed
      ?'You have already seen the truck owner’s contact details, so cancelling now gives no refund of the connection fee.'
      :'Truck owners will no longer be able to bid. If you already paid a connection fee, a full refund (including tax) is requested.'}</p>
    <label className="demand-check"><input type="checkbox" checked={accepted} disabled={busy} onChange={event=>setAccepted(event.target.checked)}/>I understand and want to cancel this requirement.</label>
    {error&&<p className="form-error" role="alert">{error}</p>}
    <div className="demand-actions">
      <button className="secondary" disabled={busy} onClick={onClose}>Keep requirement</button>
      <button disabled={!accepted||busy} onClick={()=>void confirm()}>{busy?'Cancelling…':'Confirm cancellation'}</button>
    </div>
  </section>
}

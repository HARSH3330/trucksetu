export type DemandCargo={category:string;description:string;weight_tonnes:string;length_m:string;width_m:string;height_m:string;packages:number|null;packaging_type:string|null;dimensions_are_per_package:boolean;loading_assistance:boolean;unloading_assistance:boolean;fragile:boolean;volume_m3:string}
export type Demand={route_distance_km?:string|null;route_duration_minutes?:number|null;stop_count?:number;stops?:{address:string;activity:string|null;instructions:string|null;contact_name:string|null}[];id:string;public_id:string;revision:number;status:string;pickup_city:string;destination_city:string;pickup_address?:string;destination_address?:string;pickup_location?:{lat:number;lng:number}|null;destination_location?:{lat:number;lng:number}|null;pickup_date:string;earliest_pickup_at:string;latest_pickup_at:string;delivery_deadline_at:string;flexible_schedule:boolean;budget_amount:string|null;special_instructions?:string|null;cargo:DemandCargo}
export type DemandBid={id:string;request_id:string;version:number;request_revision:number;status:string;provider_name:string;provider_verified:boolean;amount:string;currency:string;pickup_at:string;delivery_at:string;expires_at:string;inclusions:string;exclusions:string;notes:string|null;contact_kind:'provider'|'driver';requirement?:{reference:string;pickup_city:string;destination_city:string;cargo_category:string|null;pickup_address?:string|null;destination_address?:string|null;pickup_location?:{lat:number;lng:number}|null;destination_location?:{lat:number;lng:number}|null};vehicle:{body_type:string;payload_tonnes:string;volume_m3:string}}
export type Fee={version:string|null;amount:string;total:string;currency:string;basis:string;tax_treatment:string;tax_amount:string|null;tax_rate?:string;tax_confirmed?:boolean;connection_fee_waived?:boolean;waiver_label?:string;waiver_tax_treatment?:string;test_only?:boolean;terms?:string;cancellation_terms?:string;provider_failure_terms?:string;replacement_terms?:string}
export type MarketplaceConfig={mode:string;enabled:boolean;legacy_provider_operations:boolean;provider_first_publication_available:boolean;publication_available:boolean;checkout_available:boolean;real_checkout_available:boolean;fee:Fee;driver_assignment:string|null}
export type Selection={id:string;vehicle_id:string;request_id:string;quote_id:string;booking_id:string;status:string;payment_status:string;expires_at:string;order_state:string;quote:DemandBid;fee:Fee;contact_state:string;contact_revealed_at?:string|null;credit_id?:string|null;contact_kind:'provider'|'driver';contact_label:string;assignment_state:string;freight_payment_separate:boolean;refund?:{id:string;status:string;amount:string;tax_amount:string|null;currency:string}|null}
export type PurchasedContact={state:'locked'|'eligible'|'unavailable'|'unlocked';contact_kind?:'provider'|'driver';contact_name?:string;phone?:string;phone_verified?:boolean;email?:string;driver_name?:string;driver_phone?:string;driver_phone_verified?:boolean;notice?:string}
export type Draft={id:string;version:number;payload:Record<string,string|boolean>;updated_at:string}
export const money=(amount:string,currency='INR')=>new Intl.NumberFormat('en-IN',{style:'currency',currency,maximumFractionDigits:2}).format(Number(amount))
export const dateTime=(value:string)=>new Date(value).toLocaleString('en-IN',{dateStyle:'medium',timeStyle:'short'})
export const stateLabel=(value:string)=>({published:'Open for bids',pending:'Awaiting connection fee',selection_pending:'Connection fee pending',allocated:'Booked',active:'Bid submitted',selected:'Selected — connection fee pending',accepted:'Selected — connection fee paid',paid:'Connection fee paid',review_required:'Operations review required',connection_fee_pending:'Connection fee pending',cancelled:'Cancelled',withdrawn:'Withdrawn',expired:'Expired',superseded:'Replaced by a newer bid',completed:'Completed'}[value]||value.replaceAll('_',' '))

export function connectionRefundMessage(status:string,amount:string,currency='INR'){
 const full=money(amount,currency)
 if(status==='requested')return `Full refund requested: ${full} including tax. Processing is pending; contact access is blocked.`
 if(status==='pending')return `Refund processing is pending: ${full} including tax. Contact access remains blocked.`
 if(status==='unknown')return `Refund execution is not confirmed. The ${full} refund obligation remains open and contact is blocked.`
 if(status==='failed'||status==='review_required')return `Refund needs operations review. The ${full} refund obligation remains open and contact is blocked.`
 if(status==='processed')return `Refund status recorded as processed: ${full}. Contact access remains blocked.`
 if(status==='no_captured_payment')return 'Connection cancelled. No captured payment is recorded and no refund has been executed.'
 if(status==='credit_returned')return 'Connection cancelled. Your free connection is back in your account to use on another bid.'
 return 'Connection cancelled. Contact was revealed; ordinary cancellation has no refund.'
}

/** Road distance worked out by Google Routes on the server; never estimated in the browser. */
export function roadDistance(item:{route_distance_km?:string|null;route_duration_minutes?:number|null}):string{
  const km=Number(item.route_distance_km)
  if(!item.route_distance_km||!Number.isFinite(km))return 'Road distance not available yet'
  const shown=km>=100?String(Math.round(km)):String(Number(km.toFixed(1)))
  const minutes=item.route_duration_minutes
  if(!minutes)return `${shown} km by road`
  const hours=Math.floor(minutes/60),rest=minutes%60
  const time=hours?`${hours} h${rest?` ${rest} min`:''}`:`${rest} min`
  return `${shown} km by road · about ${time} drive`
}

type LoadSchedule={earliest_pickup_at:string;latest_pickup_at?:string|null;delivery_deadline_at?:string|null;budget_amount?:string|null;cargo:{fragile?:boolean}}

/** What and when the customer asked for, in words, for every load card. */
export function loadDetails(item:LoadSchedule):string[]{
  const lines=[item.latest_pickup_at?`Pickup between ${dateTime(item.earliest_pickup_at)} and ${dateTime(item.latest_pickup_at)}`:`Pickup from ${dateTime(item.earliest_pickup_at)}`]
  if(item.delivery_deadline_at)lines.push(`Deliver by ${dateTime(item.delivery_deadline_at)}`)
  if(item.budget_amount)lines.push(`Customer budget: ${money(item.budget_amount)}`)
  if(item.cargo.fragile)lines.push('Fragile goods: handle with care')
  return lines
}

/** Card heading: the exact pickup and drop when the viewer may see them (verified truck owners, the customer), else the cities. */
export function routeEnds(item:{pickup_city:string;destination_city:string;pickup_address?:string|null;destination_address?:string|null}){
  const from=item.pickup_address?.trim(),to=item.destination_address?.trim()
  return from&&to?{from,to,exact:true}:{from:item.pickup_city,to:item.destination_city,exact:false}
}

/** Paid with money or waived with a free-connection credit: the contact can be unlocked. */
export const connectionSettled=(item:{status:string;payment_status:string})=>item.status==='paid'&&['captured','waived'].includes(item.payment_status)

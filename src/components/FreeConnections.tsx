import {useState} from 'react'
import type {Fee} from '../lib/demand-types'
import {money} from '../lib/demand-types'
import './FreeTrips.css'

export type Credit={id:string;status:string;kind?:string;expires_at?:string|null;label:string;can_use_credits?:boolean;verification_required_reason?:string|null;usable?:boolean}
/** Optional counts are read only when the server sends them; older servers send just the monthly figures. */
export type ReferralInfo={enabled:false}|{enabled:true;code:string;link:string;monthly_limit:number;rewards_this_month:number;reward:string;remaining_this_month?:number;monthly_limit_reached?:boolean;counts?:{pending?:number;rewarded?:number;limit_reached?:number}}
/** GET /connection-credits/mine, normalised: today a plain list; newer servers wrap it with whether credits can be used yet. */
export type CreditWallet={credits:Credit[];canUse:boolean;reason:string|null}

const day=(iso:string)=>new Date(iso).toLocaleDateString('en-IN',{day:'numeric',month:'short',year:'numeric',timeZone:'Asia/Kolkata'})
export const creditDate=day

const isCredit=(value:unknown):value is Credit=>Boolean(value)&&typeof value==='object'&&typeof (value as Credit).id==='string'&&typeof (value as Credit).status==='string'

const text=(value:unknown)=>typeof value==='string'&&value.trim()?value:null

/**
 * Accepts GET /connection-credits/mine (a list; each item may carry can_use_credits and verification_required_reason)
 * or GET /connection-credits/summary ({can_use_credits,verification_required_reason,credits}). Missing can_use_credits means true.
 */
export function creditWallet(payload:unknown):CreditWallet{
  if(Array.isArray(payload)){
    const credits=payload.filter(isCredit),locked=credits.find(credit=>credit.can_use_credits===false)
    return {credits,canUse:!locked,reason:locked?text(locked.verification_required_reason):null}
  }
  if(!payload||typeof payload!=='object')return {credits:[],canUse:true,reason:null}
  const body=payload as Record<string,unknown>
  const list=[body.credits,body.items].find(Array.isArray) as unknown[]|undefined
  const nested=creditWallet((list||[]))
  const canUse=body.can_use_credits!==false&&nested.canUse
  return {credits:nested.credits,canUse,reason:canUse?null:text(body.verification_required_reason)||nested.reason}
}

/** Credits the customer can still apply: available and not past their expiry. */
export function usableCredits(credits:Credit[]|unknown,now=new Date()){
  return creditWallet(credits).credits.filter(credit=>credit.status==='available'&&(!credit.expires_at||new Date(credit.expires_at)>now))
}

/** Plain wording for the connection fee: the configured amount when known, never a hard-coded figure. */
export function feeName(fee?:Pick<Fee,'total'|'currency'>|null){
  return fee&&fee.total&&Number.isFinite(Number(fee.total))?`${money(fee.total,fee.currency||'INR')} connection fee`:'connection fee'
}

/** Free connections and the invite link on My requirements (owner decisions 22 Nov 2026). */
export default function FreeConnections({credits,referral,fee,now=new Date()}:{credits:Credit[]|unknown;referral:ReferralInfo;fee?:Pick<Fee,'total'|'currency'>|null;now?:Date}){
  const [copied,setCopied]=useState(false)
  const wallet=creditWallet(credits)
  const usable=usableCredits(wallet.credits,now)
  const next=usable.map(credit=>credit.expires_at).filter((value):value is string=>Boolean(value)).sort()[0]
  if(!usable.length&&!referral.enabled)return null
  async function copy(link:string){try{await navigator.clipboard.writeText(link);setCopied(true)}catch{setCopied(false)}}
  return <section className="free-connections" aria-label="Free connections and invites">
    {usable.length>0&&<div><h2>You have {usable.length} free connection{usable.length>1?'s':''}</h2>{wallet.canUse
      ?<p>The {feeName(fee)} is waived when you choose a bid: tap &ldquo;Use my free connection&rdquo; on the bid you pick.{next?` The next one expires on ${day(next)}.`:''}</p>
      :<p>{wallet.reason||'Verify your PAN to use your free connection.'}{next?` The next one expires on ${day(next)}.`:''}</p>}</div>}
    {referral.enabled&&<div><h2>Invite a business</h2><p>{referral.reward}</p><p className="invite-link"><code>{referral.link}</code><button type="button" className="secondary" onClick={()=>void copy(referral.link)}>Copy invite link</button>{copied&&<span role="status">Copied</span>}</p><small>{referral.rewards_this_month} of {referral.monthly_limit} invite rewards used this month.</small></div>}
    <a className="free-connections-more" href="#rewards">See all free trips &amp; referrals</a>
  </section>
}

import {useState} from 'react'

export type Credit={id:string;status:string;kind?:string;expires_at?:string|null;label:string}
export type ReferralInfo={enabled:false}|{enabled:true;code:string;link:string;monthly_limit:number;rewards_this_month:number;reward:string}

const day=(iso:string)=>new Date(iso).toLocaleDateString('en-IN',{day:'numeric',month:'short',year:'numeric',timeZone:'Asia/Kolkata'})

/** Credits the customer can still apply: available and not past their expiry. */
export function usableCredits(credits:Credit[],now=new Date()){
  return credits.filter(credit=>credit.status==='available'&&(!credit.expires_at||new Date(credit.expires_at)>now))
}

/** Free connections and the invite link on My requirements (owner decisions 22 Nov 2026). */
export default function FreeConnections({credits,referral,now=new Date()}:{credits:Credit[];referral:ReferralInfo;now?:Date}){
  const [copied,setCopied]=useState(false)
  const usable=usableCredits(credits,now)
  const next=usable.map(credit=>credit.expires_at).filter((value):value is string=>Boolean(value)).sort()[0]
  if(!usable.length&&!referral.enabled)return null
  async function copy(link:string){try{await navigator.clipboard.writeText(link);setCopied(true)}catch{setCopied(false)}}
  return <section className="free-connections" aria-label="Free connections and invites">
    {usable.length>0&&<div><h2>You have {usable.length} free connection{usable.length>1?'s':''}</h2><p>The ₹99 connection fee is waived when you choose a bid: tap &ldquo;Use my free connection&rdquo; on the bid you pick.{next?` The next one expires on ${day(next)}.`:''}</p></div>}
    {referral.enabled&&<div><h2>Invite a business</h2><p>{referral.reward}</p><p className="invite-link"><code>{referral.link}</code><button type="button" className="secondary" onClick={()=>void copy(referral.link)}>Copy invite link</button>{copied&&<span role="status">Copied</span>}</p><small>{referral.rewards_this_month} of {referral.monthly_limit} invite rewards used this month.</small></div>}
  </section>
}

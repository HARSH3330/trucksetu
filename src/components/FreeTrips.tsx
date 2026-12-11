import {useCallback,useEffect,useState} from 'react'
import {Gift} from 'lucide-react'
import {apiFetch,publicFetch,type CurrentUser} from '../lib/api'
import './FreeTrips.css'
import type {Fee,MarketplaceConfig} from '../lib/demand-types'
import type {View} from '../lib/routes'
import {creditDate,creditWallet,feeName,usableCredits,type Credit,type CreditWallet,type ReferralInfo} from './FreeConnections'

type FeeLike=Pick<Fee,'total'|'currency'>|null

const KIND_LABELS:Record<string,string>={
  welcome:'Welcome free connection',
  referral:'Referral reward',
  referral_reward:'Referral reward',
  referrer:'Referral reward',
  referred:'Referral reward',
  provider_failure:'Given by support after a truck owner did not do the job',
}

export function creditTitle(credit:Credit){return (credit.kind&&KIND_LABELS[credit.kind])||credit.label||'Free connection'}

/** What the customer can do with one credit, in plain words. */
export function creditStatus(credit:Credit,canUse:boolean,now=new Date()):{text:string;tone:'ok'|'warn'|'muted'}{
  const expired=credit.status==='expired'||(credit.status==='available'&&Boolean(credit.expires_at)&&new Date(credit.expires_at as string)<=now)
  if(expired)return {text:'Expired',tone:'muted'}
  if(credit.status==='available')return canUse?{text:'Ready to use',tone:'ok'}:{text:'Locked until your PAN is verified',tone:'warn'}
  if(credit.status==='reserved')return {text:'Held for a booking you are paying for',tone:'muted'}
  if(credit.status==='redeemed')return {text:'Used',tone:'muted'}
  return {text:credit.status.replaceAll('_',' '),tone:'muted'}
}

const num=(value:unknown)=>typeof value==='number'&&Number.isFinite(value)?value:null

export function FreeTripsView({wallet,referral,fee,now=new Date(),onVerify,copied=null,onCopy=()=>{},onShare,canShare=false}:{wallet:CreditWallet;referral:ReferralInfo;fee:FeeLike;now?:Date;onVerify:()=>void;copied?:'code'|'link'|null;onCopy?:(what:'code'|'link',text:string)=>void;onShare?:()=>void;canShare?:boolean}){
  const usable=usableCredits(wallet.credits,now)
  const fees=feeName(fee)
  const tally=referral.enabled&&referral.counts&&typeof referral.counts==='object'?referral.counts:null
  const pending=num(tally?.pending),rewarded=num(tally?.rewarded),overLimit=num(tally?.limit_reached)
  const joined=tally&&[pending,rewarded,overLimit].some(value=>value!==null)?(pending||0)+(rewarded||0)+(overLimit||0):null
  const counts:[string,number|null][]=[['Friends who joined',joined],['Waiting for their first paid connection',pending],['Rewards earned',rewarded],['Joined after the monthly limit',overLimit||null]]
  const shownCounts=counts.filter((entry):entry is [string,number]=>entry[1]!==null)
  const limitReached=referral.enabled&&(referral.monthly_limit_reached===true||referral.rewards_this_month>=referral.monthly_limit)
  const shareText=referral.enabled?`Join me on TransivoX to find trucks. Sign up with my invite link: ${referral.link}`:''
  return <div className="free-trips">
    <section className="panel free-trips-section" aria-labelledby="free-trips-credits">
      <h2 id="free-trips-credits">Your free connections</h2>
      <p className="free-trips-summary"><strong>{usable.length}</strong> {usable.length===1?'free connection':'free connections'} {wallet.canUse?'ready to use':'waiting for you'}</p>
      <p>A free connection waives the {fees} when you choose a bid. Every new customer gets one welcome free connection at sign-up.</p>
      {!wallet.canUse&&<div className="free-trips-callout" role="note">
        <p><b>Verify your PAN to use your free connection.</b> {wallet.reason&&wallet.reason!=='Verify your PAN to use your free connection.'?wallet.reason:'Your free connections stay in your account and unlock as soon as your PAN is approved.'}</p>
        <button type="button" onClick={onVerify}>Verify your PAN</button>
      </div>}
      {wallet.credits.length?<ul className="free-trips-list">{wallet.credits.map(credit=>{const state=creditStatus(credit,wallet.canUse,now);return <li key={credit.id}>
        <div><b>{creditTitle(credit)}</b><small>{credit.expires_at?`${state.text==='Expired'?'Expired on':'Expires on'} ${creditDate(credit.expires_at)}`:'No expiry date'}</small></div>
        <span className={`free-trips-status tone-${state.tone}`}>{state.text}</span>
      </li>})}</ul>:<p className="free-trips-empty">You have no free connections yet.</p>}
    </section>
    {referral.enabled&&<section className="panel free-trips-section" aria-labelledby="free-trips-referrals">
      <h2 id="free-trips-referrals">Invite a business, both get a free connection</h2>
      <div className="free-trips-code">
        <span>Your referral code</span>
        <code>{referral.code}</code>
        <button type="button" className="secondary" onClick={()=>onCopy('code',referral.code)} aria-label="Copy referral code">Copy code</button>
      </div>
      <div className="free-trips-code invite-link">
        <span>Your invite link</span>
        <code>{referral.link}</code>
        <button type="button" className="secondary" onClick={()=>onCopy('link',referral.link)}>Copy invite link</button>
        {canShare&&onShare&&<button type="button" onClick={onShare}>Share invite</button>}
        <a className="free-trips-whatsapp" href={`https://wa.me/?text=${encodeURIComponent(shareText)}`} target="_blank" rel="noopener noreferrer">Share on WhatsApp</a>
      </div>
      <p role="status" className="free-trips-copied">{copied==='code'?'Referral code copied.':copied==='link'?'Invite link copied.':''}</p>
      <h3>How referrals work</h3>
      <ol className="free-trips-steps">
        <li>Send your invite link to a business that needs trucks.</li>
        <li>They sign up with your link or code.</li>
        <li>When they complete their first paid connection and reveal the truck owner&rsquo;s contact, you each get one free connection.</li>
      </ol>
      <p className="free-trips-note">You can earn up to {referral.monthly_limit} referral rewards a month. Rewards are free connections, not cash.</p>
      {limitReached&&<p className="free-trips-note"><b>You have reached this month&rsquo;s limit.</b> Friends can still join with your link; new rewards start again next month.</p>}
      <dl className="free-trips-counts">
        <div><dt>Rewards this month</dt><dd>{referral.rewards_this_month} of {referral.monthly_limit}</dd></div>
        {shownCounts.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
    </section>}
    <p className="free-trips-support">If a truck owner fails to do the job, TransivoX support can give you a free connection after reviewing what happened. <a href="#support">Contact support</a></p>
  </div>
}

/** "Free trips & referrals" page, opened from the gift icon in the signed-in header. */
export default function FreeTrips({user,onNavigate,onSignIn}:{user:CurrentUser|null;onNavigate:(view:View)=>void;onSignIn:()=>void}){
  const customer=Boolean(user?.roles.includes('customer'))
  const [state,setState]=useState<'loading'|'ready'|'error'>('loading')
  const [wallet,setWallet]=useState<CreditWallet>({credits:[],canUse:true,reason:null})
  const [referral,setReferral]=useState<ReferralInfo>({enabled:false})
  const [fee,setFee]=useState<FeeLike>(null)
  const [copied,setCopied]=useState<'code'|'link'|null>(null)
  const load=useCallback(()=>{
    if(!customer)return ()=>{}
    let alive=true
    setState('loading')
    apiFetch<unknown>('/connection-credits/summary').catch(()=>apiFetch<unknown>('/connection-credits/mine'))
      .then(payload=>{if(alive){setWallet(creditWallet(payload));setState('ready')}})
      .catch(()=>{if(alive)setState('error')})
    apiFetch<ReferralInfo>('/referrals/mine')
      .then(value=>{if(alive)setReferral(value&&value.enabled===true&&typeof value.code==='string'&&typeof value.link==='string'?value:{enabled:false})})
      .catch(()=>{if(alive)setReferral({enabled:false})})
    publicFetch<MarketplaceConfig>('/marketplace')
      .then(config=>{if(alive)setFee(config?.fee?.total?config.fee:null)})
      .catch(()=>{if(alive)setFee(null)})
    return ()=>{alive=false}
  },[customer,user?.id])
  useEffect(()=>load(),[load])
  async function copy(what:'code'|'link',text:string){try{await navigator.clipboard.writeText(text);setCopied(what)}catch{setCopied(null)}}
  const canShare=typeof navigator!=='undefined'&&typeof navigator.share==='function'
  async function share(){if(!referral.enabled)return;try{await navigator.share({title:'Join TransivoX',text:'Find trucks on TransivoX with my invite link.',url:referral.link})}catch{/* dismissed */}}
  return <main className="page free-trips-page">
    <div className="page-title"><h1><Gift aria-hidden="true"/> Free trips &amp; referrals</h1><p>See your free connections, when they expire and how to earn more.</p></div>
    {!user?<section className="panel"><p>Sign in to see your free connections and invite link.</p><button type="button" onClick={onSignIn}>Sign in</button></section>
      :!customer?<section className="panel"><p>Free connections and referrals are available to customer accounts.</p></section>
      :state==='loading'?<p role="status">Loading your free connections…</p>
      :state==='error'?<section className="panel" role="alert"><p>We couldn&rsquo;t load your free connections. Check your connection and try again.</p><button type="button" onClick={()=>load()}>Try again</button></section>
      :<FreeTripsView wallet={wallet} referral={referral} fee={fee} onVerify={()=>onNavigate('kyc')} copied={copied} onCopy={(what,text)=>void copy(what,text)} onShare={()=>void share()} canShare={canShare}/>}
  </main>
}

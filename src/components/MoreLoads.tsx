import {LOADS_PER_PAGE} from '../lib/provider-loads'

/** The end of the truck owner's list: how much of it is shown, and the next page. */
export default function MoreLoads({shown,more,busy,error,onMore}:{shown:number;more:boolean;busy:boolean;error:string;onMore:()=>void}){
  if(!more&&shown<=LOADS_PER_PAGE)return null
  return <div className="demand-more">
    <p role="status">{busy?'Loading more loads…':more?`Showing the first ${shown} open loads.`:`All ${shown} open loads are shown.`}</p>
    {error&&<p role="alert">{error}</p>}
    {more&&<button type="button" className="secondary" aria-disabled={busy} onClick={()=>{if(!busy)onMore()}}>Show more loads</button>}
  </div>
}

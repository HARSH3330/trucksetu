/** Invite codes from links like https://www.transivox.in/?ref=AB12CD34, kept for this tab until sign-up. */
const KEY='transivox-referral'
type Store={getItem:(key:string)=>string|null;setItem:(key:string,value:string)=>void}

const session=():Store|null=>{try{return window.sessionStorage}catch{return null}}

export function captureReferral(search:string,storage:Store|null=session()){
  try{
    const code=new URLSearchParams(search).get('ref')?.trim().toUpperCase()
    if(code&&/^[A-Z0-9]{4,16}$/.test(code))storage?.setItem(KEY,code)
  }catch{/* storage blocked: the invite simply isn't remembered */}
}

export function readReferral(storage:Store|null=session()):string|null{
  try{return storage?.getItem(KEY)||null}catch{return null}
}

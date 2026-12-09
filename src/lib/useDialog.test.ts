import {afterEach,describe,expect,it,vi} from 'vitest'

// The support panel reuses this shared modal helper; run its effect without a browser DOM.
const effects=vi.hoisted(()=>({queue:[] as (()=>void|(()=>void))[]}))
vi.mock('react',()=>({
  useRef:(value:unknown)=>({current:value}),
  useEffect:(effect:()=>void|(()=>void))=>{effects.queue.push(effect)},
}))
import {useDialog} from './useDialog'

type Handler=(event:{key:string;shiftKey?:boolean;preventDefault:()=>void})=>void
function setup(){
  const launcher={focus:vi.fn()}
  const closeButton={focus:vi.fn(),getClientRects:()=>[1]}
  let handler:Handler|null=null
  const element={
    focus:vi.fn(),
    contains:()=>true,
    querySelectorAll:()=>[closeButton],
    addEventListener:(_type:string,fn:Handler)=>{handler=fn},
    removeEventListener:vi.fn(),
  }
  const body={style:{overflow:'auto'}}
  vi.stubGlobal('document',{activeElement:launcher,body})
  const close=vi.fn()
  effects.queue=[]
  const ref=useDialog(close) as unknown as {current:unknown}
  ref.current=element
  const cleanup=effects.queue[0]()
  return {launcher,closeButton,body,close,cleanup,press:(key:string)=>handler?.({key,preventDefault:vi.fn()})}
}
afterEach(()=>vi.unstubAllGlobals())

describe('shared dialog behaviour used by the support panel',()=>{
  it('moves focus inside, locks page scroll and closes on Escape',()=>{
    const h=setup()
    expect(h.closeButton.focus).toHaveBeenCalled()
    expect(h.body.style.overflow).toBe('hidden')
    h.press('Escape')
    expect(h.close).toHaveBeenCalledOnce()
  })
  it('restores page scroll and focus to the launcher when it closes',()=>{
    const h=setup()
    if(typeof h.cleanup==='function')h.cleanup()
    expect(h.body.style.overflow).toBe('auto')
    expect(h.launcher.focus).toHaveBeenCalled()
  })
})

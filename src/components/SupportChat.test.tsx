import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it} from 'vitest'
import {SupportLauncherButton,supportLauncherLabel} from './SupportChatLauncher'
import {NewSupportConversation,SupportPanelFrame,SupportThreadList,SupportThreadView} from './SupportChatPanel'
import type {SupportConfig,SupportMessage,SupportThread} from '../lib/support'

const noop=()=>{}
const config:SupportConfig={enabled:true,hours:'Mon–Fri, 10am–6pm IST',reply_promise:'We usually reply within 2 hours.',online:true}
const thread=(overrides:Partial<SupportThread>={}):SupportThread=>({id:'t1',public_id:'SUP-7F3A9C',topic:'payment',status:'awaiting_user',booking_id:null,booking_public_id:null,last_message_at:'2026-12-08T10:00:00Z',created_at:'2026-12-08T09:00:00Z',unread:false,...overrides})
const msg=(id:string,sender_role:SupportMessage['sender_role'],body:string):SupportMessage=>({id,sender_role,body,created_at:`2026-12-08T10:0${id}:00Z`})
const threadView=(overrides:Partial<Parameters<typeof SupportThreadView>[0]>={})=>renderToStaticMarkup(<SupportThreadView thread={thread()} messages={[]} state="ready" draft="" sending={false} failure={null} onDraft={noop} onSend={noop} onBack={noop} onRetryLoad={noop} onStartNew={noop} {...overrides}/>)

describe('support launcher',()=>{
  it('shows an icon and the visible text Help without a badge when nothing is unread',()=>{
    const html=renderToStaticMarkup(<SupportLauncherButton count={0} expanded={false} onClick={noop}/>)
    expect(html).toMatch(/<button[^>]*class="support-launcher"/)
    expect(html).toContain('<svg')
    expect(html).toMatch(/>Help</)
    expect(html).not.toContain('support-launcher-badge')
    expect(html).toContain('aria-label="Help and support"')
  })
  it('shows a badge only with real unread conversations',()=>{
    const html=renderToStaticMarkup(<SupportLauncherButton count={2} expanded={false} onClick={noop}/>)
    expect(html).toMatch(/class="support-launcher-badge"[^>]*>2</)
    expect(supportLauncherLabel(2)).toBe('Help and support, 2 unread')
    expect(supportLauncherLabel(120)).toBe('Help and support, 99+ unread')
  })
})

describe('support panel frame',()=>{
  it('is a named modal dialog with hours, reply promise and the safety note',()=>{
    const html=renderToStaticMarkup(<SupportPanelFrame config={config} onClose={noop}><p>body</p></SupportPanelFrame>)
    expect(html).toMatch(/role="dialog"/)
    expect(html).toMatch(/aria-modal="true"/)
    const labelledBy=html.match(/aria-labelledby="([^"]+)"/)?.[1]
    expect(labelledBy).toBeTruthy()
    expect(html).toMatch(new RegExp(`<h2[^>]*id="${labelledBy}"[^>]*>Help &amp; support</h2>`))
    expect(html).toContain('Mon–Fri, 10am–6pm IST')
    expect(html).toContain('We usually reply within 2 hours.')
    expect(html).toContain('Don&#x27;t share OTPs, passwords, card or Aadhaar numbers here.')
    expect(html).toMatch(/<button[^>]*aria-label="Close help and support"/)
    expect(html).not.toContain('offline right now')
  })
  it('says when support is offline',()=>{
    const html=renderToStaticMarkup(<SupportPanelFrame config={{...config,online:false}} onClose={noop}><p/></SupportPanelFrame>)
    expect(html).toContain('We&#x27;re offline right now')
  })
})

describe('conversation list',()=>{
  it('shows an honest empty state',()=>{
    const html=renderToStaticMarkup(<SupportThreadList state="ready" threads={[]} onOpen={noop} onRetry={noop}/>)
    expect(html).toContain('No conversations yet. Start one below.')
  })
  it('lists reference, topic, status in words and an unread marker',()=>{
    const html=renderToStaticMarkup(<SupportThreadList state="ready" threads={[thread({unread:true,booking_public_id:'BK-1001'}),thread({id:'t2',public_id:'SUP-0002',topic:'account',status:'closed'})]} onOpen={noop} onRetry={noop}/>)
    expect(html).toContain('SUP-7F3A9C')
    expect(html).toContain('Payment or refund')
    expect(html).toContain('TransivoX replied')
    expect(html).toContain('BK-1001')
    expect(html).toContain('New reply')
    expect(html).toContain('Closed')
    expect(html.match(/New reply/g)).toHaveLength(1)
  })
  it('shows loading and a retryable error',()=>{
    expect(renderToStaticMarkup(<SupportThreadList state="loading" threads={[]} onOpen={noop} onRetry={noop}/>)).toContain('Loading your conversations')
    const failed=renderToStaticMarkup(<SupportThreadList state="error" threads={[]} onOpen={noop} onRetry={noop}/>)
    expect(failed).toMatch(/role="alert"/)
    expect(failed).toMatch(/<button[^>]*>Retry<\/button>/)
  })
})

describe('new conversation form',()=>{
  const form=(overrides:Partial<Parameters<typeof NewSupportConversation>[0]>={})=>renderToStaticMarkup(<NewSupportConversation topic="booking" bookingId="" message="" bookings={[{id:'b1',public_id:'BK-1001',status:'booking_confirmed',pickup:'Pune',destination:'Mumbai'}]} sending={false} failure={null} onChange={noop} onSubmit={noop} {...overrides}/>)
  it('offers the topics, an optional booking picker and a labelled 2000 character message box',()=>{
    const html=form()
    for(const label of ['Booking','Payment or refund','KYC / verification','Account','Other'])expect(html).toContain(label)
    expect(html).toMatch(/<legend[^>]*>Topic<\/legend>/)
    expect(html).toContain('No booking')
    expect(html).toContain('BK-1001')
    expect(html).toMatch(/<label[^>]*for="support-new-message"[^>]*>Message<\/label>/)
    expect(html).toMatch(/<textarea[^>]*id="support-new-message"[^>]*maxLength="2000"/)
    expect(html).toMatch(/<button[^>]*type="submit"[^>]*disabled=""[^>]*>Send<\/button>/)
  })
  it('keeps the draft and offers Retry after a failed send',()=>{
    const html=form({message:'Refund not received',failure:{kind:'failed',message:'Message not sent. Your text is kept; try again.'}})
    expect(html).toContain('Refund not received</textarea>')
    expect(html).toMatch(/role="alert"[^>]*>Message not sent. Your text is kept; try again./)
    expect(html).toMatch(/<button[^>]*>Retry<\/button>/)
  })
  it('disables Send while sending',()=>{
    expect(form({message:'Hello',sending:true})).toMatch(/<button[^>]*type="submit"[^>]*disabled=""[^>]*>Sending…<\/button>/)
  })
})

describe('thread view',()=>{
  it('labels support and system messages and puts mine on the right',()=>{
    const html=threadView({messages:[msg('1','user','My refund?'),msg('2','admin','Checking now'),msg('3','system','We are offline')]})
    expect(html.indexOf('My refund?')).toBeLessThan(html.indexOf('Checking now'))
    expect(html).toMatch(/class="support-msg mine"/)
    expect(html).toMatch(/class="support-msg support"[^>]*>.*TransivoX Support/s)
    expect(html).toMatch(/class="support-msg notice"/)
    expect(html).toMatch(/<label[^>]*for="support-reply"[^>]*>Reply<\/label>/)
    expect(html).toMatch(/<textarea[^>]*id="support-reply"[^>]*maxLength="2000"/)
  })
  it('shows the closed message with a way to start again instead of the reply box',()=>{
    const html=threadView({thread:thread({status:'closed'})})
    expect(html).toContain('This conversation is closed. Please start a new one.')
    expect(html).toMatch(/<button[^>]*>Start a new conversation<\/button>/)
    expect(html).not.toContain('support-reply')
  })
  it('shows the closed message after a 409 on send',()=>{
    const html=threadView({draft:'Hello',failure:{kind:'closed',message:'This conversation is closed. Please start a new one.'}})
    expect(html).toContain('This conversation is closed. Please start a new one.')
    expect(html).not.toContain('support-reply')
  })
  it('keeps the draft with Retry after a failed reply and explains rate limits',()=>{
    const failed=threadView({draft:'Any update?',failure:{kind:'failed',message:'Message not sent. Your text is kept; try again.'}})
    expect(failed).toContain('Any update?</textarea>')
    expect(failed).toMatch(/<button[^>]*>Retry<\/button>/)
    const limited=threadView({draft:'Any update?',failure:{kind:'rate',message:"You're sending messages too quickly. Please wait a minute."}})
    expect(limited).toContain('You&#x27;re sending messages too quickly. Please wait a minute.')
  })
  it('shows loading and a retryable error for the thread',()=>{
    expect(threadView({state:'loading'})).toContain('Loading messages')
    expect(threadView({state:'error'})).toMatch(/<button[^>]*>Retry<\/button>/)
  })
})

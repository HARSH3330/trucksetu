import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it} from 'vitest'
import {AdminSupportList,AdminSupportThreadDetail,CloseSupportForm} from './SupportInbox'
import type {AdminSupportDetail,AdminSupportThread} from '../lib/support'

const noop=()=>{}
const thread=(overrides:Partial<AdminSupportThread>={}):AdminSupportThread=>({id:'t1',public_id:'SUP-7F3A9C',topic:'booking',status:'open',booking_id:'b1',booking_public_id:'BK-1001',last_message_at:'2026-12-08T10:00:00Z',created_at:'2026-12-08T09:00:00Z',unread:true,user:{id:'u1',name:'Asha Rao',roles:['customer'],masked_phone:'******4321'},last_message_preview:'Truck has not arrived',...overrides})
const detail=(overrides:Partial<AdminSupportDetail>={}):AdminSupportDetail=>({thread:thread(),booking:{public_id:'BK-1001',status:'booking_confirmed'},items:[{id:'m1',sender_role:'user',body:'Truck has not arrived',created_at:'2026-12-08T10:00:00Z'},{id:'m2',sender_role:'admin',body:'Calling the provider',created_at:'2026-12-08T10:05:00Z'}],...overrides})
const view=(overrides:Partial<Parameters<typeof AdminSupportThreadDetail>[0]>={})=>renderToStaticMarkup(<AdminSupportThreadDetail detail={detail()} draft="" sending={false} failure="" busy={false} onDraft={noop} onSend={noop} onStatus={noop} onStartClose={noop} {...overrides}/>)

describe('admin support list',()=>{
  it('shows reference, user, topic, status in words, preview and unread in a scrollable list',()=>{
    const html=renderToStaticMarkup(<AdminSupportList items={[thread()]} selectedId="" onSelect={noop}/>)
    expect(html).toContain('support-inbox-list')
    expect(html).toContain('SUP-7F3A9C')
    expect(html).toContain('Asha Rao')
    expect(html).toContain('Booking')
    expect(html).toContain('Waiting for TransivoX')
    expect(html).toContain('Truck has not arrived')
    expect(html).toContain('Unread')
  })
  it('says when nothing matches',()=>{
    expect(renderToStaticMarkup(<AdminSupportList items={[]} selectedId="" onSelect={noop}/>)).toContain('No support conversations match these filters.')
  })
})

describe('admin support thread',()=>{
  it('shows minimal user and booking context, the messages and a reply box',()=>{
    const html=view()
    expect(html).toContain('Asha Rao')
    expect(html).toContain('customer')
    expect(html).toContain('******4321')
    expect(html).toContain('BK-1001')
    expect(html).toContain('booking confirmed')
    expect(html.indexOf('Truck has not arrived')).toBeLessThan(html.indexOf('Calling the provider'))
    expect(html).toMatch(/<label[^>]*for="admin-support-reply"[^>]*>Reply to user<\/label>/)
    expect(html).toMatch(/<button[^>]*>Resolve<\/button>/)
    expect(html).toMatch(/<button[^>]*>Close<\/button>/)
    expect(html).not.toMatch(/>Reopen</)
  })
  it('offers Reopen and no reply box for a closed thread',()=>{
    const html=view({detail:detail({thread:thread({status:'closed'})})})
    expect(html).toMatch(/<button[^>]*>Reopen<\/button>/)
    expect(html).not.toMatch(/>Resolve</)
    expect(html).not.toContain('admin-support-reply')
  })
})

describe('closing a support thread',()=>{
  const form=(overrides:Partial<Parameters<typeof CloseSupportForm>[0]>={})=>renderToStaticMarkup(<CloseSupportForm publicId="SUP-7F3A9C" reason="" confirming={false} busy={false} error="" onReason={noop} onContinue={noop} onConfirm={noop} onCancel={noop} {...overrides}/>)
  it('requires a 3 to 500 character reason before continuing',()=>{
    const html=form()
    expect(html).toMatch(/<textarea[^>]*minLength="3"[^>]*maxLength="500"/)
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>Continue<\/button>/)
    expect(form({reason:'Duplicate'})).not.toMatch(/<button[^>]*disabled=""[^>]*>Continue<\/button>/)
  })
  it('asks for confirmation and explains that closing is final for the user',()=>{
    const html=form({reason:'Duplicate',confirming:true})
    expect(html).toContain('The user cannot reply to a closed conversation')
    expect(html).toMatch(/<button[^>]*>Confirm close<\/button>/)
  })
})

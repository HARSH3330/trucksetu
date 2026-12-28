import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it,vi} from 'vitest'
import AdminRecords,{AuditRow,BookingRow,DisputeRow,RequirementRow,UserRow,submitAdminAccess} from './AdminRecords'

const person={id:'u1',name:'Fictional Fleet',email:'fleet@example.com',status:'active',roles:['fleet_owner'],email_verified:false,mobile:'••••0001',mobile_verified:true,customer_kyc_status:null,provider_kyc_status:'registered'}
const noop=()=>{}

it('shows loading without invented admin records',()=>{
  const html=renderToStaticMarkup(<AdminRecords/>);
  expect(html).toContain('Loading operational records')
  expect(html).not.toContain('Harsh')
  expect(html).toContain('>Requirements</button>')
})

it('opens the status form right under the person, not at the bottom of the page',()=>{
  const closed=renderToStaticMarkup(<UserRow item={person} open={false} busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(closed).toContain('class="admin-record"')
  expect(closed).toMatch(/<button[^>]*>Change account status<\/button>/)
  const open=renderToStaticMarkup(<UserRow item={person} open busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(open).toMatch(/<article class="admin-record">.*Change status: Fictional Fleet.*<\/article>/s)
  expect(open).toContain('Suspend')
  expect(open).toContain('signed out everywhere')
})

it('never offers status changes for admin accounts',()=>{
  const html=renderToStaticMarkup(<UserRow item={{...person,roles:['superadmin']}} open={false} busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(html).not.toContain('Change account status')
  expect(html).toContain('Admin accounts are managed separately')
})

it('shows each verification status in words on every account',()=>{
  const html=renderToStaticMarkup(<UserRow item={person} open={false} busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(html).toContain('Email: not verified')
  expect(html).toContain('Phone ••••0001: verified')
  expect(html).toContain('Provider verification: registered')
  expect(html).not.toContain('Edit verification')
})

it('lets only the superadmin edit email and phone verification, with a reason',()=>{
  const closed=renderToStaticMarkup(<UserRow item={person} superadmin open={false} busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(closed).toMatch(/<button[^>]*>Edit verification<\/button>/)
  const open=renderToStaticMarkup(<UserRow item={person} superadmin open="verification" busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(open).toContain('Edit verification: Fictional Fleet')
  expect(open).toContain('Mark email verified')
  expect(open).toContain('Mark phone not verified')
  expect(open).toContain('kept in the audit log')
  expect(open).not.toContain('Change status:')
})

it('lists requirements with a clear TEST badge and bid count',()=>{
  const html=renderToStaticMarkup(<RequirementRow item={{id:'r1',reference:'TS-REQ-2026-T8123',route:'Mumbai → Pune',status:'published',pickup_date:'2026-11-13',customer_name:'TransivoX TEST customer',bid_count:0,is_test:true}}/>)
  expect(html).toContain('TS-REQ-2026-T8123')
  expect(html).toContain('Mumbai → Pune')
  expect(html).toContain('TEST data')
  expect(html).toContain('0 bids')
})

it('warns when the phone is already verified on another account and asks the superadmin to confirm',()=>{
  const shared={...person,email_verified:true,mobile_verified:false,mobile_shared_count:1}
  expect(renderToStaticMarkup(<UserRow item={shared} open={false} busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)).toContain('Warning: this phone number is also verified on 1 other account')
  const open=renderToStaticMarkup(<UserRow item={shared} superadmin open="verification" busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(open).toContain('Mark phone verified')
  expect(open).toMatch(/role="alert"[^>]*>.*also verified on 1 other account/s)
  expect(open).toMatch(/<input type="checkbox" required=""[^>]*\/>Verify anyway/)
})

it('offers dispute and audit tabs next to the other records',()=>{
  const html=renderToStaticMarkup(<AdminRecords/>)
  expect(html).toContain('>Disputes</button>')
  expect(html).toContain('>Audit log</button>')
  expect(renderToStaticMarkup(<AdminRecords initialTab="disputes"/>)).toMatch(/aria-pressed="true"[^>]*>Disputes</)
})

it('shows who serves a booking, its trips, disputes and connection fee without contact details',()=>{
  const html=renderToStaticMarkup(<BookingRow item={{id:'b1',reference:'TS-BK-1',customer_name:'Fictional Customer',status:'disputed',total_amount:'750.00',provider_names:['Fictional Fleet'],trip_statuses:['driver_assigned'],driver_assigned:true,open_disputes:1,connection_fee:{status:'paid',payment_status:'captured',contact_revealed:true}}}/>)
  expect(html).toContain('TS-BK-1')
  expect(html).toContain('Fictional Fleet')
  expect(html).toContain('Trips: driver assigned · driver assigned')
  expect(html).toContain('1 open dispute')
  expect(html).toContain('Connection fee: paid · payment captured · contact revealed')
})

const dispute={id:'d1',booking_id:'b1',booking_reference:'TS-BK-1',booking_status:'disputed',category:'delivery_delay',description:'The fictional truck never arrived.',status:'open',priority:'normal',raised_by_name:'Fictional Customer',resolution:null,resolved_at:null,created_at:'2026-11-15T10:00:00Z',restores_booking_to:'booking_confirmed'}
it('lets an admin resolve an open dispute only with a written resolution',()=>{
  const closed=renderToStaticMarkup(<DisputeRow item={dispute} open={false} busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(closed).toContain('The fictional truck never arrived.')
  expect(closed).toContain('delivery delay')
  expect(closed).toMatch(/<button[^>]*>Resolve dispute<\/button>/)
  const open=renderToStaticMarkup(<DisputeRow item={dispute} open busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(open).toContain('Resolve dispute: TS-BK-1')
  expect(open).toContain('booking goes back to booking confirmed')
  expect(open).toContain('kept in the audit log')
  expect(open).toMatch(/<button disabled=""[^>]*>Confirm resolution<\/button>/)
  const resolved=renderToStaticMarkup(<DisputeRow item={{...dispute,status:'resolved',resolution:'Rescheduled pickup.'}} open={false} busy={false} onOpen={noop} onClose={noop} onSaved={noop}/>)
  expect(resolved).not.toContain('Resolve dispute')
  expect(resolved).toContain('Resolution: Rescheduled pickup.')
})

it('shows who did what, why and what changed in the audit log',()=>{
  const html=renderToStaticMarkup(<AuditRow item={{id:'a1',actor_id:'u9',actor_name:'Fictional Owner',actor_email:'ow•••@example.com',action:'dispute.resolved',entity_type:'dispute',entity_id:'d1',reason:'Rescheduled pickup.',changes:{status:['open','resolved']},request_id:null,created_at:'2026-11-15T10:00:00Z'}}/>)
  expect(html).toContain('dispute.resolved')
  expect(html).toContain('Fictional Owner')
  expect(html).toContain('Reason: Rescheduled pickup.')
  expect(html).toContain('status: open → resolved')
  const system=renderToStaticMarkup(<AuditRow item={{id:'a2',actor_id:null,actor_name:null,actor_email:null,action:'connection.refund_reconciled',entity_type:'demand_selection',entity_id:null,reason:null,changes:{},request_id:null,created_at:'2026-11-15T10:00:00Z'}}/>)
  expect(system).toContain('System')
})

describe('admin access',()=>{
  const customer={...person,name:'Fictional Helper',roles:['customer'],email_verified:true}
  const admin={...customer,roles:['admin','customer']}
  const row=(item:typeof person,props:Partial<React.ComponentProps<typeof UserRow>>={})=>renderToStaticMarkup(<UserRow item={item} superadmin open={false} busy={false} onOpen={noop} onClose={noop} onSaved={noop} {...props}/>)
  const note='Admin accounts are managed separately.'

  it('offers to give access only to the superadmin, on active accounts with no truck role',()=>{
    expect(row(customer)).toMatch(/<button class="secondary">Give admin access<\/button>/)
    expect(row({...customer,email_verified:false})).toContain('Give admin access')
    expect(row(customer,{superadmin:false})).not.toContain('admin access')
    expect(row({...customer,status:'suspended'})).not.toContain('admin access')
    for(const role of ['provider','fleet_owner','driver'])expect(row({...customer,roles:['customer',role]})).not.toContain('admin access')
  })

  it('offers to remove access only to the superadmin, and never on a superadmin account',()=>{
    expect(row(admin)).toMatch(/<button class="secondary">Remove admin access<\/button>/)
    expect(row(admin)).not.toContain(note)
    expect(row(admin)).not.toContain('Give admin access')
    expect(row(admin)).not.toContain('Change account status')
    expect(row({...admin,status:'suspended'})).toContain('Remove admin access')
    expect(row(admin,{superadmin:false})).toContain(note)
    expect(row(admin,{superadmin:false})).not.toContain('Remove admin access')
    for(const roles of [['superadmin'],['admin','superadmin']]){
      expect(row({...admin,roles})).toContain(note)
      expect(row({...admin,roles})).not.toContain('Remove admin access')
    }
  })

  it('does not open the form where the button is not offered',()=>{
    expect(row(customer,{open:'admin',superadmin:false})).not.toContain('<form')
    expect(row({...customer,roles:['driver']},{open:'admin'})).not.toContain('<form')
    expect(row({...admin,roles:['superadmin']},{open:'admin'})).not.toContain('<form')
  })

  it('explains what an admin can do and how they sign in before access is given',()=>{
    const html=row(customer,{open:'admin'})
    expect(html).toMatch(/<h3 tabindex="-1">Give admin access: Fictional Helper<\/h3>/i)
    for(const text of ['private ID documents','approve verification','suspend users','change prices','confirm payments and refunds','cannot add or remove admins','edit verified contact details','signed out','email and password, not Google','Recover password','two-step login','Account help'])expect(html).toContain(text)
    expect(html).toContain('Reason (kept in the audit log, at least 10 characters)<textarea')
    expect(html).toMatch(/Your own password<input[^>]*type="password"/)
    expect(html).toMatch(/autocomplete="current-password"/i)
    expect(html).toMatch(/maxlength="72"/i)
    expect(html).toMatch(/<button disabled="">Give admin access now<\/button>/)
    expect(html).toContain('>Cancel</button>')
    expect(html).not.toContain('role="alert"')
  })

  it('asks for a verified email before access can be given',()=>{
    const html=row({...customer,email_verified:false},{open:'admin'})
    expect(html).toMatch(/role="alert"[^>]*>[^<]*verify their email first/)
    expect(html).toMatch(/<button disabled="">Give admin access now<\/button>/)
  })

  it('explains what happens when access is removed',()=>{
    const html=row({...admin,email_verified:false},{open:'admin'})
    expect(html).toContain('Remove admin access: Fictional Helper')
    for(const text of ['signed out everywhere at once','two-step login is cleared','normal account keeps working','recovery codes','forget their password','Recover password'])expect(html).toContain(text)
    expect(html).toMatch(/<button disabled="">Remove admin access now<\/button>/)
    expect(html).not.toContain('role="alert"')
  })

  const submit=async(item:typeof person,answer:()=>Promise<unknown>)=>{
    const calls={fetcher:vi.fn((_path:string,_init:RequestInit)=>answer()),onSaved:vi.fn(),setError:vi.fn(),setPassword:vi.fn()}
    const done=await submitAdminAccess(item,{reason:'  Helps on office days  ',password:' own password '},calls)
    return {...calls,done}
  }
  it('sends the trimmed reason and the exact password, then says what changed',async()=>{
    const given=await submit(customer,async()=>({id:'u1',roles:['admin','customer']}))
    expect(given.fetcher).toHaveBeenCalledWith('/admin/users/u1/admin-access',{method:'POST',body:JSON.stringify({access:'grant',reason:'Helps on office days',password:' own password '})})
    expect(given.done).toBe(true)
    expect(given.onSaved).toHaveBeenCalledWith('Fictional Helper is now an admin. They must sign in again with their email and password.')
    const removed=await submit(admin,async()=>({id:'u1',roles:['customer']}))
    expect(JSON.parse(String(removed.fetcher.mock.calls[0][1].body)).access).toBe('remove')
    expect(removed.onSaved).toHaveBeenCalledWith('Fictional Helper is no longer an admin and is signed out everywhere.')
  })
  it('clears the password and shows the reason after a failed attempt',async()=>{
    const failed=await submit(customer,()=>Promise.reject(new Error('Fictional refusal')))
    expect(failed.done).toBe(false)
    expect(failed.setPassword).toHaveBeenCalledWith('')
    expect(failed.setError).toHaveBeenLastCalledWith('Fictional refusal')
    expect(failed.onSaved).not.toHaveBeenCalled()
  })
})

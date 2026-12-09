import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it,vi} from 'vitest'
import {NotificationList,notificationLink,openNotification,readAllNotifications} from './LiveCommunications'
import type {NotificationFeed,NotificationItem} from '../lib/api'

const item=(overrides:Partial<NotificationItem>={}):NotificationItem=>({id:'n1',event_type:'bid.received',title:'New bid on your load',body:'A truck owner placed a bid on Delhi → Jaipur.',read:false,created_at:'2026-12-08T06:00:00Z',entity_type:'transport_request',entity_id:'r1',link_view:'requirements',...overrides})
const noop=()=>{}

describe('notification links',()=>{
  it('accepts only the allowed app views',()=>{
    expect(notificationLink(item({link_view:'requirements'}))).toBe('requirements')
    expect(notificationLink(item({link_view:'loads'}))).toBe('loads')
    expect(notificationLink(item({link_view:'bookings'}))).toBe('bookings')
    expect(notificationLink(item({link_view:'communications'}))).toBe('communications')
    expect(notificationLink(item({link_view:'admin'}))).toBeNull()
    expect(notificationLink(item({link_view:'https://evil.example'}))).toBeNull()
    expect(notificationLink(item({link_view:null}))).toBeNull()
  })
})

describe('notification list',()=>{
  const feed:NotificationFeed={unread_count:1,items:[item(),item({id:'n2',read:true,link_view:null,title:'Booking message',body:'You have a new message.'})]}
  it('shows title, body, time, an Open action for linked items and Mark all as read',()=>{
    const html=renderToStaticMarkup(<NotificationList feed={feed} busy={false} error="" onOpen={noop} onMarkRead={noop} onMarkAll={noop}/>)
    expect(html).toContain('New bid on your load')
    expect(html).toContain('A truck owner placed a bid on Delhi → Jaipur.')
    expect(html).toContain('<time dateTime="2026-12-08T06:00:00Z"')
    expect(html.match(/>Open</g)).toHaveLength(1)
    expect(html).toMatch(/<button[^>]*class="notification-open"[^>]*aria-label="Open: New bid on your load"/)
    const markAll=html.match(/<button[^>]*class="notification-mark-all"[^>]*>(?:<svg.*?<\/svg>)?\s*Mark all as read<\/button>/)?.[0]
    expect(markAll).toBeDefined()
    expect(markAll).not.toContain('disabled')
    expect(html).toContain('Unread')
  })
  it('disables Mark all as read when nothing is unread',()=>{
    const html=renderToStaticMarkup(<NotificationList feed={{unread_count:0,items:[item({read:true})]}} busy={false} error="" onOpen={noop} onMarkRead={noop} onMarkAll={noop}/>)
    expect(html).toMatch(/<button[^>]*class="notification-mark-all"[^>]*disabled=""[^>]*>(?:<svg.*?<\/svg>)?\s*Mark all as read<\/button>/)
  })
  it('shows an empty state and an honest error message',()=>{
    const empty=renderToStaticMarkup(<NotificationList feed={{unread_count:0,items:[]}} busy={false} error="" onOpen={noop} onMarkRead={noop} onMarkAll={noop}/>)
    expect(empty).toContain('No notifications yet.')
    const failed=renderToStaticMarkup(<NotificationList feed={feed} busy={false} error="Could not mark notifications as read. Try again." onOpen={noop} onMarkRead={noop} onMarkAll={noop}/>)
    expect(failed).toMatch(/role="alert"[^>]*>Could not mark notifications as read. Try again./)
  })
})

describe('notification actions',()=>{
  it('Open marks an unread item read, signals the badge and navigates',async()=>{
    const calls:string[]=[]
    const fetcher=vi.fn(async(path:string,init?:RequestInit)=>{calls.push(`${init?.method||'GET'} ${path}`);return {unread_count:0,items:[]}})
    const navigate=vi.fn(),changed=vi.fn()
    await openNotification(item(),{fetcher,navigate,changed})
    expect(calls).toEqual(['POST /notifications/n1/read'])
    expect(changed).toHaveBeenCalledOnce()
    expect(navigate).toHaveBeenCalledWith('requirements')
  })
  it('Open on a read item navigates without another read call',async()=>{
    const fetcher=vi.fn(),navigate=vi.fn(),changed=vi.fn()
    await openNotification(item({read:true,link_view:'bookings'}),{fetcher,navigate,changed})
    expect(fetcher).not.toHaveBeenCalled()
    expect(navigate).toHaveBeenCalledWith('bookings')
  })
  it('Open still navigates when marking read fails',async()=>{
    const fetcher=vi.fn().mockRejectedValue(new Error('offline')),navigate=vi.fn(),changed=vi.fn()
    await openNotification(item(),{fetcher,navigate,changed})
    expect(navigate).toHaveBeenCalledWith('requirements')
    expect(changed).not.toHaveBeenCalled()
  })
  it('Open on a support reply opens the support panel instead of a page',async()=>{
    const fetcher=vi.fn(),navigate=vi.fn(),changed=vi.fn(),openSupport=vi.fn(),openAdminSupport=vi.fn()
    await openNotification(item({read:true,link_view:'support'}),{fetcher,navigate,changed,openSupport,openAdminSupport})
    expect(openSupport).toHaveBeenCalledOnce()
    expect(navigate).not.toHaveBeenCalled()
    expect(openAdminSupport).not.toHaveBeenCalled()
  })
  it('Open on a new support message takes an admin to the support inbox',async()=>{
    const fetcher=vi.fn(),navigate=vi.fn(),changed=vi.fn(),openSupport=vi.fn(),openAdminSupport=vi.fn()
    await openNotification(item({read:true,link_view:'admin-support'}),{fetcher,navigate,changed,openSupport,openAdminSupport})
    expect(openAdminSupport).toHaveBeenCalledOnce()
    expect(navigate).toHaveBeenCalledWith('admin')
    expect(openSupport).not.toHaveBeenCalled()
  })
  it('shows Open for support notifications',()=>{
    const html=renderToStaticMarkup(<NotificationList feed={{unread_count:0,items:[item({read:true,link_view:'support',title:'TransivoX Support replied'})]}} busy={false} error="" onOpen={noop} onMarkRead={noop} onMarkAll={noop}/>)
    expect(html).toMatch(/aria-label="Open: TransivoX Support replied"/)
  })
  it('read-all posts once, reloads the feed and signals the badge',async()=>{
    const calls:string[]=[]
    const reloaded:NotificationFeed={unread_count:0,items:[item({read:true})]}
    const fetcher=vi.fn(async(path:string,init?:RequestInit)=>{calls.push(`${init?.method||'GET'} ${path}`);return path==='/notifications/read-all'?{updated:1}:reloaded})
    const changed=vi.fn()
    await expect(readAllNotifications({fetcher,changed})).resolves.toEqual(reloaded)
    expect(calls).toEqual(['POST /notifications/read-all','GET /notifications'])
    expect(changed).toHaveBeenCalledOnce()
  })
  it('read-all failure rejects so the screen can show an error',async()=>{
    const fetcher=vi.fn().mockRejectedValue(new Error('offline')),changed=vi.fn()
    await expect(readAllNotifications({fetcher,changed})).rejects.toThrow()
    expect(changed).not.toHaveBeenCalled()
  })
})

import {describe,expect,it,vi} from 'vitest'
import {ApiError,type CurrentUser} from './api'
import {CLOSED_MESSAGE,FORBIDDEN_MESSAGE,RATE_LIMIT_MESSAGE,SUPPORT_TOPICS,adminSupportPath,canUseSupportChat,changeSupportStatus,closeReasonError,loadSupportConfig,loadSupportUnreadCount,mergeMessages,messagesPath,postSupportMessage,sendFailure,startSupportThread,statusLabel,supportErrorText,topicLabel,type SupportMessage} from './support'

const user=(roles:string[]):CurrentUser=>({id:'u1',full_name:'Asha Rao',roles})
const config={enabled:true,hours:'Mon–Fri, 10am–6pm IST',reply_promise:'We usually reply within 2 hours.',online:true}
const message=(id:string,created_at:string,overrides:Partial<SupportMessage>={}):SupportMessage=>({id,sender_role:'user',body:`Message ${id}`,created_at,...overrides})

describe('who sees support chat',()=>{
  it('is for signed-in customers, providers, fleet owners and drivers only',()=>{
    expect(canUseSupportChat(null)).toBe(false)
    for(const role of ['customer','provider','fleet_owner','driver'])expect(canUseSupportChat(user([role]))).toBe(true)
    expect(canUseSupportChat(user(['admin']))).toBe(false)
    expect(canUseSupportChat(user(['superadmin']))).toBe(false)
    expect(canUseSupportChat(user(['customer','admin']))).toBe(false)
  })
  it('loads the config and hides the launcher when disabled, missing or failing',async()=>{
    await expect(loadSupportConfig(vi.fn().mockResolvedValue(config))).resolves.toEqual(config)
    await expect(loadSupportConfig(vi.fn().mockResolvedValue({...config,enabled:false}))).resolves.toBeNull()
    await expect(loadSupportConfig(vi.fn().mockRejectedValue(new ApiError(404,'Not found')))).resolves.toBeNull()
    await expect(loadSupportConfig(vi.fn().mockRejectedValue(new Error('offline')))).resolves.toBeNull()
    await expect(loadSupportConfig(vi.fn().mockResolvedValue(null))).resolves.toBeNull()
    const fetcher=vi.fn().mockResolvedValue(config)
    await loadSupportConfig(fetcher)
    expect(fetcher).toHaveBeenCalledWith('/support/config')
  })
  it('reads the unread count from the support endpoint',async()=>{
    const fetcher=vi.fn().mockResolvedValue({unread_count:3})
    await expect(loadSupportUnreadCount(fetcher)).resolves.toBe(3)
    expect(fetcher).toHaveBeenCalledWith('/support/unread-count')
  })
})

describe('labels in words',()=>{
  it('offers the five agreed topics',()=>{
    expect(SUPPORT_TOPICS.map(([,label])=>label)).toEqual(['Booking','Payment or refund','KYC / verification','Account','Other'])
    expect(topicLabel('payment')).toBe('Payment or refund')
  })
  it('describes each status without relying on colour',()=>{
    expect(statusLabel('open')).toBe('Waiting for TransivoX')
    expect(statusLabel('awaiting_user')).toBe('TransivoX replied')
    expect(statusLabel('resolved')).toBe('Resolved')
    expect(statusLabel('closed')).toBe('Closed')
  })
})

describe('starting and replying',()=>{
  it('posts the exact body to start a conversation linked to a booking',async()=>{
    const created={thread:{id:'t1'},messages:[]}
    const fetcher=vi.fn().mockResolvedValue(created)
    await expect(startSupportThread(fetcher,{topic:'payment',bookingId:'b1',message:'  Refund not received  '})).resolves.toBe(created)
    expect(fetcher).toHaveBeenCalledWith('/support/threads',{method:'POST',body:JSON.stringify({topic:'payment',booking_id:'b1',message:'Refund not received'})})
  })
  it('sends booking_id null when no booking is picked',async()=>{
    const fetcher=vi.fn().mockResolvedValue({})
    await startSupportThread(fetcher,{topic:'other',bookingId:'',message:'Hello'})
    expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({topic:'other',booking_id:null,message:'Hello'})
  })
  it('posts a reply body to the thread',async()=>{
    const fetcher=vi.fn().mockResolvedValue({})
    await postSupportMessage(fetcher,'t 1','Any update?')
    expect(fetcher).toHaveBeenCalledWith('/support/threads/t%201/messages',{method:'POST',body:JSON.stringify({body:'Any update?'})})
  })
  it('explains a closed conversation, rate limits and other failures',()=>{
    expect(sendFailure(new ApiError(409,'This conversation is closed. Please start a new one.'))).toEqual({kind:'closed',message:CLOSED_MESSAGE})
    expect(sendFailure(new ApiError(429,'Too many requests'))).toEqual({kind:'rate',message:RATE_LIMIT_MESSAGE})
    expect(RATE_LIMIT_MESSAGE).toBe("You're sending messages too quickly. Please wait a minute.")
    expect(sendFailure(new ApiError(404,'Booking not found'))).toEqual({kind:'failed',message:'Booking not found'})
    expect(sendFailure(new ApiError(500,'Traceback: secret'))).toEqual({kind:'failed',message:'Message not sent. Your text is kept; try again.'})
    expect(sendFailure(new Error('Failed to fetch')).kind).toBe('failed')
    expect(sendFailure(new ApiError(401,'Sign in')).kind).toBe('signed-out')
  })
})

describe('polling a thread',()=>{
  it('asks only for messages after the newest one shown',()=>{
    expect(messagesPath('t1')).toBe('/support/threads/t1/messages')
    expect(messagesPath('t1','2026-12-08T10:00:00+00:00')).toBe('/support/threads/t1/messages?after=2026-12-08T10%3A00%3A00%2B00%3A00')
  })
  it('appends new messages oldest first without duplicates',()=>{
    const a=message('a','2026-12-08T10:00:00Z'),b=message('b','2026-12-08T10:01:00Z'),c=message('c','2026-12-08T10:02:00Z')
    expect(mergeMessages([a,b],[b,c]).map(item=>item.id)).toEqual(['a','b','c'])
    expect(mergeMessages([c],[a]).map(item=>item.id)).toEqual(['a','c'])
  })
})

describe('admin support inbox',()=>{
  it('puts every filter in the query string for server-side paging',()=>{
    expect(adminSupportPath({status:'active',topic:'',q:'',unreadOnly:false,page:1})).toBe('/admin/support/threads?status=active&page=1&page_size=25')
    expect(adminSupportPath({status:'awaiting_user',topic:'payment',q:' SUP-7F3A9C ',unreadOnly:true,page:3})).toBe('/admin/support/threads?status=awaiting_user&page=3&page_size=25&topic=payment&q=SUP-7F3A9C&unread_only=true')
  })
  it('requires a 3 to 500 character reason to close',()=>{
    expect(closeReasonError('')).toBe('Give a reason of at least 3 characters.')
    expect(closeReasonError(' ab ')).toBe('Give a reason of at least 3 characters.')
    expect(closeReasonError('Duplicate')).toBe('')
    expect(closeReasonError('x'.repeat(501))).toBe('Keep the reason under 500 characters.')
  })
  it('does not call the API to close without a valid reason',async()=>{
    const fetcher=vi.fn()
    await expect(changeSupportStatus(fetcher,'t1','closed','')).rejects.toThrow('Give a reason of at least 3 characters.')
    expect(fetcher).not.toHaveBeenCalled()
  })
  it('posts status changes with the trimmed reason only when closing',async()=>{
    const fetcher=vi.fn().mockResolvedValue({thread:{}})
    await changeSupportStatus(fetcher,'t1','closed','  Duplicate of SUP-1  ')
    await changeSupportStatus(fetcher,'t1','resolved')
    expect(fetcher.mock.calls).toEqual([
      ['/admin/support/threads/t1/status',{method:'POST',body:JSON.stringify({status:'closed',reason:'Duplicate of SUP-1'})}],
      ['/admin/support/threads/t1/status',{method:'POST',body:JSON.stringify({status:'resolved'})}],
    ])
  })
  it('explains forbidden access plainly',()=>{
    expect(supportErrorText(new ApiError(403,'Forbidden'))).toBe(FORBIDDEN_MESSAGE)
    expect(FORBIDDEN_MESSAGE).toBe('Your account does not have access to this.')
    expect(supportErrorText(new ApiError(404,'Not found'))).toBe('Support chat is turned off or this conversation no longer exists.')
    expect(supportErrorText(new Error('boom'))).toBe('Support messages could not be loaded. Try again.')
  })
})

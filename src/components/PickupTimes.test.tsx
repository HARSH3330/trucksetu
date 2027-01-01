import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it} from 'vitest'
import PickupTimes from './PickupTimes'

const now=new Date(2026,11,28,9,0)
const show=(values:Partial<Parameters<typeof PickupTimes>[0]>={})=>renderToStaticMarkup(<PickupTimes start="" end="" deadline="" flexible={false} panVerified={false} onChange={()=>{throw new Error('must not change values while rendering')}} now={now} {...values}/>)
const tomorrow={start:'2026-12-29T06:00',end:'2026-12-29T12:00',deadline:'2026-12-30T21:00'}
const typed={start:'2026-12-29T07:15',end:'2026-12-29T09:45',deadline:'2026-12-31T18:20'}
const checked=(html:string)=>[...html.matchAll(/<input type="radio"[^>]*>/g)].map(match=>match[0]).filter(input=>input.includes('checked')).map(input=>/value="(\w+)"/.exec(input)![1])

describe('pickup and delivery times',()=>{
  it('asks three required questions with nothing chosen',()=>{
    const html=show()
    for(const text of ['Pickup day','Pickup time','Deliver by','Today','Tomorrow','Pick a date','Morning','Afternoon','Evening','Any time','Same day','Next day','Within 3 days'])expect(html).toContain(text)
    expect(checked(html)).toEqual([])
    expect(html).not.toContain('type="datetime-local"')
    expect(html).not.toContain('type="date"')
    expect(html).not.toContain('Truck owners have little time')
    expect(html).toContain('<button type="button" class="secondary">Set exact times</button>')
  })
  it('restores the choices and says the result in a status sentence',()=>{
    const html=show(tomorrow)
    expect(checked(html)).toEqual(['tomorrow','morning','next'])
    expect(html).toMatch(/role="status"[^>]*><p>Pickup Tue 29 Dec, 6 am–12 pm\. Deliver by Wed 30 Dec, 9 pm\.<\/p><\/div>/)
  })
  it('shows labelled date boxes that cannot go before today or before pickup',()=>{
    const html=show({start:'2027-01-10T06:00',end:'2027-01-10T12:00',deadline:'2027-01-20T21:00'})
    expect(html).toMatch(/<label>Pickup date<input[^>]*type="date"[^>]*min="2026-12-28"[^>]*value="2027-01-10"/)
    expect(html).toMatch(/<label>Delivery date<input[^>]*type="date"[^>]*min="2027-01-10"[^>]*value="2027-01-20"/)
  })
  it("warns about today's pickup, and about PAN only when it is not verified",()=>{
    const today={start:'2026-12-28T12:00',end:'2026-12-28T17:00',deadline:'2026-12-28T21:00'}
    expect(show(today)).toContain('Truck owners have little time to bid.')
    expect(show(today)).toContain('PAN is checked by a person, so today&#x27;s pickup may not be possible.')
    expect(show({...today,panVerified:true})).toContain('Truck owners have little time to bid.')
    expect(show({...today,panVerified:true})).not.toContain('PAN is checked')
    expect(show(tomorrow)).not.toContain('PAN is checked')
  })
  it('opens unmatched times in the three exact boxes, unchanged',()=>{
    const html=show({...typed,flexible:true})
    for(const [label,value] of [['Earliest pickup — local time',typed.start],['Latest pickup — local time',typed.end],['Delivery deadline — local time',typed.deadline]]){
      const box=new RegExp(`<label>${label}<input([^>]*)>`).exec(html)![1]
      expect(box).toContain('type="datetime-local"')
      expect(box).toContain('required')
      expect(box).toContain(`value="${value}"`)
    }
    expect(html).toMatch(/<label class="demand-check"><input type="checkbox"[^>]*checked=""[^>]*\/>My pickup timing is flexible within this window<\/label>/)
    expect(html).toContain('<button type="button" class="secondary">Use simple choices</button>')
    expect(html).not.toContain('type="radio"')
  })
  it('always offers flexible timing, as the form did before',()=>{
    expect(show(tomorrow)).toContain('My pickup timing is flexible within this window')
    expect(show({...tomorrow,flexible:true})).toContain('My pickup timing is flexible within this window')
  })
  it('alerts about a passed pickup and asks for a new day',()=>{
    const html=show({start:'2026-12-20T06:00',end:'2026-12-20T12:00',deadline:'2026-12-21T21:00'})
    expect(html).toMatch(/role="alert"[^>]*>.*has passed/)
    expect(checked(html)).toEqual(['morning','next'])
    expect(html).not.toContain('Pickup Sun 20 Dec')
    expect(show({...typed,start:'2026-12-28T07:15'})).toMatch(/role="alert"[^>]*>.*has passed/)
    expect(show(tomorrow)).not.toContain('role="alert"')
  })
})

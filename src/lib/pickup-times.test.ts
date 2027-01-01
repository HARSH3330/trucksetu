import {describe,expect,it} from 'vitest'
import {blankChoice,buildTimes,dayOptions,deliverOptions,describeTimes,openTimes,pickTimes,pickupDate,pickupTimeProblem,readChoice,slotOptions,syncTimes,toExact,toSimple,typeExact,type PickupChoice,type Times} from './pickup-times'

/** Local wall-clock dates, so the tests hold in any time zone. */
const at=(day:string,time:string)=>new Date(`${day}T${time}`)
const choice=(patch:Partial<PickupChoice>):PickupChoice=>({...blankChoice,...patch})
const none:Times={start:'',end:'',deadline:''}
const morning=at('2026-12-28','06:10')

describe('building times from simple choices',()=>{
  it('uses the fixed pickup windows and a 9 pm deadline',()=>{
    const build=(slot:PickupChoice['slot'],deliver:PickupChoice['deliver'])=>buildTimes(choice({day:'tomorrow',slot,deliver}),morning)
    expect(build('morning','same')).toEqual({start:'2026-12-29T06:00',end:'2026-12-29T12:00',deadline:'2026-12-29T21:00'})
    expect(build('afternoon','next')).toEqual({start:'2026-12-29T12:00',end:'2026-12-29T17:00',deadline:'2026-12-30T21:00'})
    expect(build('evening','three')).toEqual({start:'2026-12-29T17:00',end:'2026-12-29T21:00',deadline:'2027-01-01T21:00'})
    expect(build('any','next')).toEqual({start:'2026-12-29T06:00',end:'2026-12-29T21:00',deadline:'2026-12-30T21:00'})
  })
  it('allows until 11 pm when a pickup window ending at 9 pm is delivered the same day',()=>{
    for(const slot of ['evening','any'] as const){
      expect(buildTimes(choice({day:'tomorrow',slot,deliver:'same'}),morning).deadline).toBe('2026-12-29T23:00')
      expect(buildTimes(choice({day:'tomorrow',slot,deliver:'date',deliverDate:'2026-12-29'}),morning).deadline).toBe('2026-12-29T23:00')
    }
  })
  it('counts calendar days over month end, year end and leap day',()=>{
    const next=(day:string,deliver:PickupChoice['deliver']='next')=>buildTimes(choice({day:'tomorrow',slot:'morning',deliver}),at(day,'23:30'))
    expect(next('2027-01-30')).toEqual({start:'2027-01-31T06:00',end:'2027-01-31T12:00',deadline:'2027-02-01T21:00'})
    expect(next('2026-12-31')).toEqual({start:'2027-01-01T06:00',end:'2027-01-01T12:00',deadline:'2027-01-02T21:00'})
    expect(next('2028-02-27').deadline).toBe('2028-02-29T21:00')
    expect(next('2028-02-28').start).toBe('2028-02-29T06:00')
    expect(next('2027-02-27').deadline).toBe('2027-03-01T21:00')
    expect(next('2028-02-27','three').deadline).toBe('2028-03-02T21:00')
  })
  it('leaves out anything that is not decided yet',()=>{
    expect(buildTimes(blankChoice,morning)).toEqual(none)
    expect(buildTimes(choice({day:'tomorrow'}),morning)).toEqual(none)
    expect(buildTimes(choice({day:'tomorrow',deliver:'next'}),morning)).toEqual(none)
    expect(buildTimes(choice({slot:'morning',deliver:'same'}),morning)).toEqual(none)
    expect(buildTimes(choice({day:'date',slot:'morning',deliver:'same'}),morning)).toEqual(none)
    expect(buildTimes(choice({day:'tomorrow',slot:'morning'}),morning)).toEqual({start:'2026-12-29T06:00',end:'2026-12-29T12:00',deadline:''})
    expect(buildTimes(choice({day:'tomorrow',slot:'morning',deliver:'date'}),morning).deadline).toBe('')
  })
  it('refuses a past pickup date, a broken date and a delivery before pickup',()=>{
    for(const date of ['2026-12-27','0002-01-01','2027-02-30','soon'])expect(buildTimes(choice({day:'date',date,slot:'morning',deliver:'same'}),morning)).toEqual(none)
    expect(buildTimes(choice({day:'tomorrow',slot:'morning',deliver:'date',deliverDate:'2026-12-28'}),morning)).toEqual({start:'2026-12-29T06:00',end:'2026-12-29T12:00',deadline:''})
  })
})

describe("today's pickup",()=>{
  const start=(time:string,slot:PickupChoice['slot']='any')=>buildTimes(choice({day:'today',slot,deliver:'next'}),at('2026-12-28',time)).start
  it('starts at least an hour from now, rounded up to the half hour',()=>{
    expect(start('09:00')).toBe('2026-12-28T10:00')
    expect(start('09:00:01')).toBe('2026-12-28T10:30')
    expect(start('09:01')).toBe('2026-12-28T10:30')
    expect(start('09:30')).toBe('2026-12-28T10:30')
    expect(start('09:31')).toBe('2026-12-28T11:00')
    expect(start('03:00')).toBe('2026-12-28T06:00')
    expect(start('09:00','afternoon')).toBe('2026-12-28T12:00')
  })
  it('applies the same margin when today is picked as a date',()=>{
    expect(buildTimes(choice({day:'date',date:'2026-12-28',slot:'any',deliver:'next'}),at('2026-12-28','09:01')).start).toBe('2026-12-28T10:30')
  })
  it('disables a slot with under an hour left and says why',()=>{
    const slots=(time:string)=>slotOptions('2026-12-28',at('2026-12-28',time))
    expect(slots('10:00')[0]).toMatchObject({value:'morning',disabled:false,hint:'11 am–12 pm'})
    expect(slots('10:01')[0]).toEqual({value:'morning',label:'Morning',disabled:true,hint:'Too little time left today'})
    expect(slots('10:01').slice(1).every(slot=>!slot.disabled)).toBe(true)
    expect(slots('19:00').map(slot=>slot.disabled)).toEqual([true,true,false,false])
    expect(slots('19:01').every(slot=>slot.disabled)).toBe(true)
    expect(slotOptions('2026-12-29',at('2026-12-28','23:00')).some(slot=>slot.disabled)).toBe(false)
    expect(start('10:01','morning')).toBe('')
  })
  it('disables Today late in the evening, with a reason',()=>{
    expect(dayOptions(at('2026-12-28','19:00'))[0]).toMatchObject({value:'today',disabled:false,hint:'Mon 28 Dec'})
    expect(dayOptions(at('2026-12-28','19:01'))[0]).toMatchObject({disabled:true,hint:'No pickup time left today'})
    expect(dayOptions(at('2026-12-28','23:59')).slice(1).some(day=>day.disabled)).toBe(false)
  })
  it('clears a chosen slot that the new day no longer allows, and keeps one that fits',()=>{
    const now=at('2026-12-28','13:00'),before=choice({day:'tomorrow',slot:'morning',deliver:'same'})
    expect(pickTimes(openTimes(buildTimes(before,now),now),{day:'today'},now).times).toEqual(none)
    expect(pickTimes(openTimes(buildTimes(before,now),now),{day:'today'},now).state.choice.slot).toBe('')
    expect(pickTimes(openTimes(buildTimes({...before,slot:'evening'},now),now),{day:'today'},now).times.start).toBe('2026-12-28T17:00')
  })
})

describe('recognising stored times',()=>{
  it('round trips every combination at every half hour of the day',()=>{
    for(const day of ['2026-12-28','2026-12-31','2027-01-29','2028-02-27'])for(let half=0;half<48;half++){
      const now=at(day,`${String(half>>1).padStart(2,'0')}:${half%2?'31':'00'}`)
      const later=pickupDate(choice({day:'tomorrow'}),now).slice(0,4)+'-12-31'
      for(const pickup of [{day:'today'},{day:'tomorrow'},{day:'date',date:later}] as const)for(const slot of ['morning','afternoon','evening','any'] as const)for(const deliver of [{},{deliver:'same'},{deliver:'next'},{deliver:'three'},{deliver:'date',deliverDate:'2030-01-05'}] as const){
        const times=buildTimes(choice({...pickup,slot,...deliver}),now)
        if(!times.start)continue
        const read=readChoice(times,now)
        expect(read).not.toBe('exact')
        expect(buildTimes(read as PickupChoice,now)).toEqual(times)
        const start=at(times.start.slice(0,10),times.start.slice(11)),end=at(times.end.slice(0,10),times.end.slice(11))
        expect(start.getTime()).toBeLessThan(end.getTime())
        expect(start.getTime()-now.getTime()).toBeGreaterThanOrEqual(3600000)
        if(times.deadline)expect(end.getTime()).toBeLessThanOrEqual(new Date(times.deadline).getTime())
      }
    }
  })
  it('names the choices it reads',()=>{
    const read=(patch:Partial<PickupChoice>)=>readChoice(buildTimes(choice(patch),morning),morning)
    expect(read({day:'tomorrow',slot:'any',deliver:'same'})).toEqual(choice({day:'tomorrow',slot:'any',deliver:'same'}))
    expect(read({day:'date',date:'2027-01-10',slot:'evening',deliver:'date',deliverDate:'2027-01-20'})).toEqual(choice({day:'date',date:'2027-01-10',slot:'evening',deliver:'date',deliverDate:'2027-01-20'}))
    expect(read({day:'tomorrow',slot:'morning'})).toEqual(choice({day:'tomorrow',slot:'morning'}))
    expect(readChoice(none,morning)).toEqual(blankChoice)
  })
  it("still recognises today's shortened window later the same day",()=>{
    const times=buildTimes(choice({day:'today',slot:'afternoon',deliver:'next'}),at('2026-12-28','12:40'))
    expect(times.start).toBe('2026-12-28T14:00')
    for(const time of ['12:40','13:05','13:29','15:00','20:00'])expect(readChoice(times,at('2026-12-28',time))).toEqual(choice({day:'today',slot:'afternoon',deliver:'next'}))
  })
  it('opens anything else as exact times',()=>{
    const stored=(start:string,end:string,deadline:string)=>readChoice({start,end,deadline},morning)
    expect(stored('2026-12-29T07:00','2026-12-29T12:00','2026-12-29T21:00')).toBe('exact')
    expect(stored('2026-12-29T06:00','2026-12-30T12:00','2026-12-30T21:00')).toBe('exact')
    expect(stored('2026-12-29T06:00','2026-12-29T12:00','2026-12-29T18:00')).toBe('exact')
    expect(stored('2026-12-29T17:00','2026-12-29T21:00','2026-12-29T21:00')).toBe('exact')
    expect(stored('2026-12-29T06:00','2026-12-29T12:00','2026-12-28T21:00')).toBe('exact')
    // 10 am today was not produced by the choices at 6:10 am, so somebody typed it.
    expect(stored('2026-12-28T10:00','2026-12-28T12:00','2026-12-28T21:00')).toBe('exact')
    expect(stored('','','2026-12-29T21:00')).toBe('exact')
    expect(stored('2026-12-29T06:00','','')).toBe('exact')
    expect(stored('nonsense','nonsense','nonsense')).toBe('exact')
  })
  it('asks for a new day when the stored pickup day has passed',()=>{
    const old={start:'2026-12-20T06:00',end:'2026-12-20T12:00',deadline:'2026-12-21T21:00'}
    expect(readChoice(old,morning)).toEqual(choice({slot:'morning',deliver:'next'}))
    expect(readChoice({...old,start:'2026-12-20T10:30'},morning)).toEqual(choice({slot:'morning',deliver:'next'}))
  })
})

describe('a passed pickup time',()=>{
  const now=at('2026-12-28','10:00')
  it('is reported when under 30 minutes away',()=>{
    expect(pickupTimeProblem('',now)).toBeNull()
    expect(pickupTimeProblem('2026-12-28T10:30',now)).toBeNull()
    expect(pickupTimeProblem('2026-12-29T06:00',now)).toBeNull()
    expect(pickupTimeProblem('2026-12-28T10:29',now)).toContain('at least 30 minutes')
    expect(pickupTimeProblem('2026-12-28T10:00',now)).toContain('has passed')
    expect(pickupTimeProblem('2025-12-28T10:30',now)).toContain('has passed')
  })
  it('unselects the slot so the same one can be tapped again',()=>{
    const made=buildTimes(choice({day:'today',slot:'afternoon',deliver:'next'}),now),noon=at('2026-12-28','11:45')
    const live=syncTimes(openTimes(made,now),made,noon)
    expect(live.choice).toMatchObject({day:'today',slot:'',deliver:'next'})
    expect(pickTimes(live,{slot:'afternoon'},noon).times.start).toBe('2026-12-28T13:00')
  })
  it('unselects Today when nothing is left',()=>{
    const made=buildTimes(choice({day:'today',slot:'evening',deliver:'next'}),now)
    expect(openTimes(made,at('2026-12-28','19:30')).choice).toMatchObject({day:'',deliver:'next'})
  })
  it('keeps a stored slot that is still far enough away, even if it can no longer be newly chosen',()=>{
    const made=buildTimes(choice({day:'today',slot:'afternoon',deliver:'next'}),at('2026-12-28','14:50')),later=at('2026-12-28','15:10')
    expect(slotOptions('2026-12-28',later)[1].disabled).toBe(true)
    expect(openTimes(made,later).choice).toMatchObject({day:'today',slot:'afternoon'})
  })
})

describe('switching between simple and exact',()=>{
  const now=morning,typed={start:'2026-12-29T07:15',end:'2026-12-29T09:45',deadline:'2026-12-31T18:20'}
  it('opens unmatched values in exact mode and never rewrites them',()=>{
    const open=openTimes(typed,now)
    expect(open.exact).toBe(true)
    const simple=toSimple(typed,now)
    expect(simple).toMatchObject({exact:false,choice:blankChoice})
    expect(syncTimes(simple,typed,now)).toMatchObject({exact:false,choice:blankChoice})
    expect(toExact(simple).exact).toBe(true)
  })
  it('replaces unmatched values only once something new is picked',()=>{
    expect(pickTimes(toSimple(typed,now),{day:'tomorrow'},now).times).toEqual(none)
  })
  it('stays exact while typing, even when the values match a choice',()=>{
    let state=openTimes(typed,now),values=typed
    for(const patch of [{start:'2026-12-29T06:00'},{end:'2026-12-29T12:00'},{deadline:'2026-12-29T21:00'}]){
      state=typeExact(state,values,patch);values={...values,...patch}
      expect(syncTimes(state,values,now).exact).toBe(true)
    }
    expect(toSimple(values,now).choice).toEqual(choice({day:'tomorrow',slot:'morning',deliver:'same'}))
  })
})

describe('staying in step with the form',()=>{
  const built=pickTimes(openTimes({start:'2026-12-29T06:00',end:'2026-12-29T12:00',deadline:'2026-12-30T21:00'},morning),{slot:'any'},morning)
  it('keeps the choices when the form stores what was sent',()=>{
    expect(syncTimes(built.state,built.times,morning)).toEqual(built.state)
  })
  it('keeps Pick a date open when tomorrow is typed into it',()=>{
    const picked=pickTimes(built.state,{day:'date',date:'2026-12-29'},morning)
    expect(syncTimes(picked.state,picked.times,morning).choice.day).toBe('date')
  })
  it('follows a cleared form and a newly loaded one',()=>{
    expect(syncTimes(built.state,none,morning).choice).toEqual(blankChoice)
    expect(syncTimes(built.state,{start:'2026-12-29T07:15',end:'2026-12-29T09:45',deadline:'2026-12-31T18:20'},morning).exact).toBe(true)
  })
  it('does not move "Tomorrow" by a day when the form stays open past midnight',()=>{
    const after=at('2026-12-29','00:05'),live=syncTimes(built.state,built.times,after)
    expect(live.choice.day).toBe('today')
    expect(pickTimes(live,{deliver:'three'},after).times).toEqual({start:'2026-12-29T06:00',end:'2026-12-29T21:00',deadline:'2027-01-01T21:00'})
  })
})

describe('plain words',()=>{
  it('describes the result',()=>{
    expect(describeTimes({start:'2026-12-29T06:00',end:'2026-12-29T12:00',deadline:'2026-12-30T21:00'})).toBe('Pickup Tue 29 Dec, 6 am–12 pm. Deliver by Wed 30 Dec, 9 pm.')
    expect(describeTimes({start:'2026-12-28T10:30',end:'2026-12-28T21:00',deadline:'2026-12-28T23:00'})).toBe('Pickup Mon 28 Dec, 10:30 am–9 pm. Deliver by Mon 28 Dec, 11 pm.')
    expect(describeTimes({start:'2026-12-31T22:00',end:'2027-01-01T00:15',deadline:'2027-01-01T21:00'})).toBe('Pickup Thu 31 Dec, 10 pm – Fri 1 Jan, 12:15 am. Deliver by Fri 1 Jan, 9 pm.')
  })
  it('says nothing while incomplete',()=>{
    expect(describeTimes(none)).toBe('')
    expect(describeTimes({start:'2026-12-29T06:00',end:'2026-12-29T12:00',deadline:''})).toBe('')
  })
  it('shows the date behind each delivery choice once the pickup day is known',()=>{
    expect(deliverOptions('2026-12-31').map(option=>option.hint)).toEqual(['Thu 31 Dec','Fri 1 Jan','By Sun 3 Jan',undefined])
    expect(deliverOptions('').some(option=>option.hint)).toBe(false)
  })
})

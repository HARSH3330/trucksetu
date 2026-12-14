import {describe,expect,it} from 'vitest'
import {TRUCK_MODELS,truckModelSize} from './truck-models'

describe('common truck models',()=>{
  it('lists every truck from the owner sheet in metres, using the smaller value of a range',()=>{
    expect(TRUCK_MODELS.map(model=>[model.name,model.length,model.width,model.height])).toEqual([
      ['Tata Ace class','3.8','1.5','1.85'],
      ['Bolero Pickup classic','5.215','1.7','1.865'],
      ['LCV 14 feet','4.27','1.83','1.83'],
      ['LCV 17 feet','5.18','1.83','2.13'],
      ['SXL 32 feet','9.8','2.4','2.4'],
      ['19 feet','5.8','2.1','2.1'],
      ['22 feet','6.7','2.1','2.1'],
      ['24 feet','7.3','2.3','2.1'],
      ['32 feet','9.754','2.438','2.438'],
    ])
  })
  it('gives the size for a picked model and nothing for manual entry',()=>{
    expect(truckModelSize('lcv-17')).toEqual({length:'5.18',width:'1.83',height:'2.13'})
    expect(truckModelSize('')).toBeNull()
  })
})

import fleetSource from '../components/LiveFleet.tsx?raw'
it('offers the models in the add-truck form before the size fields, with manual entry still possible',()=>{
  const model=fleetSource.indexOf('<label>Truck model<select'),length=fleetSource.indexOf('<label>Internal length (m)<input required')
  expect(model).toBeGreaterThan(0)
  expect(model).toBeLessThan(length)
  expect(fleetSource).toContain('<option value="">Enter the size myself</option>')
})

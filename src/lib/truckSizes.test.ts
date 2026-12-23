import {describe, expect, it} from 'vitest'
import {bySize, sizeLabel, withCategorySizes} from './truckSizes'

const ace = {id: 'ace', name: 'Tata Ace class', body_type: 'any', min_capacity_tonnes: '0.100', max_capacity_tonnes: '1.000',
  internal_length_m: '3.800', internal_width_m: '1.500', internal_height_m: '1.850'}
const bare = {id: 'old', name: 'Older type', body_type: 'any', min_capacity_tonnes: '1.000', max_capacity_tonnes: '4.000',
  internal_length_m: null, internal_width_m: null, internal_height_m: null}

describe('withCategorySizes', () => {
  it('fills the truck size from the chosen type, without trailing zeros', () => {
    expect(withCategorySizes({category: '', length: '', width: '', height: '', payload: '0.8'}, ace))
      .toEqual({category: 'ace', length: '3.8', width: '1.5', height: '1.85', payload: '0.8'})
  })

  it('replaces sizes typed for a previous type', () => {
    expect(withCategorySizes({category: 'x', length: '9', width: '2', height: '2'}, ace))
      .toMatchObject({length: '3.8', width: '1.5', height: '1.85'})
  })

  it('clears the previous truck size when the new type has no stored size', () => {
    const big = {...ace, id: 'mxl', internal_length_m: '9.754', internal_width_m: '2.438', internal_height_m: '2.438'}
    const picked = withCategorySizes({category: '', length: '', width: '', height: ''}, big)
    expect(picked).toEqual({category: 'mxl', length: '9.754', width: '2.438', height: '2.438'})
    expect(withCategorySizes(picked, bare)).toEqual({category: 'old', length: '', width: '', height: ''})
  })

  it('only records the type when none is found', () => {
    expect(withCategorySizes({category: 'ace', length: '4', width: '2', height: '2'}, undefined))
      .toEqual({category: 'ace', length: '4', width: '2', height: '2'})
  })
})

describe('bySize', () => {
  const type = (id: string, max: string, length: string | null) => ({id, name: id, body_type: 'any', min_capacity_tonnes: '0', max_capacity_tonnes: max,
    internal_length_m: length, internal_width_m: null, internal_height_m: null})

  it('lists small trucks first, by body length, then by load limit', () => {
    const list = [type('sxl', '8', '9.8'), type('19ft', '9', '5.8'), type('mxl', '18', '9.754'), type('ace', '1', null), type('bolero', '2', null), type('14ft', '4', '4.27')]
    expect(bySize(list).map(item => item.id)).toEqual(['ace', 'bolero', '14ft', '19ft', 'sxl', 'mxl'])
  })

  it('does not change the list it was given', () => {
    const list = [type('b', '9', '5.8'), type('a', '1', null)]
    bySize(list)
    expect(list.map(item => item.id)).toEqual(['b', 'a'])
  })
})

describe('sizeLabel', () => {
  it('states the size of the chosen type', () => {
    expect(sizeLabel(ace)).toBe('3.8 × 1.5 × 1.85 m')
  })
  it('is empty when the type has no stored size', () => {
    expect(sizeLabel(bare)).toBe('')
    expect(sizeLabel(undefined)).toBe('')
  })
})

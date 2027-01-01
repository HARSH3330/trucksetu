import {describe, expect, it} from 'vitest'
import {GOODS_PRESETS, choosePreset, descriptionExample, flipsSize, presetFor, selectedPreset, sizeQuestion, sizeReminder} from './goods-presets'

const empty = {category: '', packaging: '', per_item: false}

describe('goods presets', () => {
  it('offers the eight agreed choices', () => {
    expect(GOODS_PRESETS.map(({label, category, packaging, perItem}) => [label, category, packaging, perItem])).toEqual([
      ['Household goods', 'Household goods', '', false],
      ['Furniture', 'Furniture', '', false],
      ['Cartons', 'Packed cartons', 'Cartons', true],
      ['Pallets', 'Palletised goods', 'Pallets', true],
      ['Machinery or parts', 'Machinery or parts', '', false],
      ['Building material', 'Building material', '', false],
      ['Bagged goods', 'Bagged goods', 'Other', false],
      ['Something else', '', '', false],
    ])
    expect(new Set(GOODS_PRESETS.map(preset => preset.key)).size).toBe(8)
  })

  it('never uses a category the server refuses, or a packaging the form does not list', () => {
    const restricted = ['chemical', 'chemicals', 'fuel', 'explosive', 'explosives', 'animal', 'animals', 'loose bulk']
    for (const preset of GOODS_PRESETS) {
      expect(restricted).not.toContain(preset.category.trim().toLowerCase())
      expect(['', 'Cartons', 'Crates', 'Pallets', 'Loose items', 'Other']).toContain(preset.packaging)
    }
  })

  it('gives each choice its own example, with no contact details or specialist goods', () => {
    expect(new Set(GOODS_PRESETS.map(preset => preset.example)).size).toBe(8)
    for (const {example} of GOODS_PRESETS) {
      expect(example.length).toBeGreaterThan(10)
      expect(example).not.toMatch(/\d{5,}|@|https?:|www\.|\.(com|in)\b/i)
      expect(example).not.toMatch(/chemical|fuel|diesel|petrol|gas|acid|paint|explosive|animal|cattle|livestock|frozen|chilled|loose bulk/i)
    }
  })

  it('finds the preset for a stored category', () => {
    expect(presetFor('')).toBeNull()
    expect(presetFor('Packed cartons')?.key).toBe('cartons')
    expect(presetFor('Cartons')?.key).toBe('other')
    expect(presetFor('packed cartons')?.key).toBe('other')
    expect(presetFor('Steel racks')?.key).toBe('other')
  })
})

describe('choosing a preset', () => {
  it('changes category, packaging and the size question only', () => {
    const form = {...empty, category: 'Furniture', weight: '400', length: '2', width: '1', height: '1', packages: '3', description: 'Desks', notes: 'Gate 2'}
    expect(choosePreset('cartons', form)).toEqual({category: 'Packed cartons', packaging: 'Cartons', per_item: true})
    for (const preset of GOODS_PRESETS) expect(Object.keys(choosePreset(preset.key, form)).sort()).toEqual(['category', 'packaging', 'per_item'])
  })
  it('replaces the packaging of the previous preset', () => {
    expect(choosePreset('furniture', {category: 'Packed cartons', packaging: 'Cartons', per_item: true})).toEqual({category: 'Furniture', packaging: '', per_item: false})
  })
  it('clears a preset category for Something else but keeps text the customer typed', () => {
    expect(choosePreset('other', {category: 'Palletised goods', packaging: 'Pallets', per_item: true})).toEqual(empty)
    expect(choosePreset('other', {category: 'Steel racks', packaging: 'Crates', per_item: true}).category).toBe('Steel racks')
  })
  it('ignores an unknown key', () => {
    const current = {category: 'Steel racks', packaging: 'Crates', per_item: true}
    expect(choosePreset('nope', current)).toEqual(current)
  })
})

describe('the selected button', () => {
  it('follows the stored category', () => {
    expect(selectedPreset('', null)).toBe('')
    expect(selectedPreset('Furniture', null)).toBe('furniture')
    expect(selectedPreset('Steel racks', null)).toBe('other')
  })
  it('stays on Something else before typing, and while the typed text happens to equal a preset', () => {
    expect(selectedPreset('', '')).toBe('other')
    expect(selectedPreset('Furniture', 'Furniture')).toBe('other')
  })
  it('follows the form again when it is changed elsewhere', () => {
    expect(selectedPreset('Furniture', 'Steel racks')).toBe('furniture')
    expect(selectedPreset('', 'Steel racks')).toBe('')
  })
})

describe('size question', () => {
  it('asks for one item and requires the count', () => {
    expect(sizeQuestion({category: 'Packed cartons', packaging: 'Cartons', per_item: true})).toEqual({title: 'Size of one carton', countLabel: 'How many cartons', countRequired: true})
    expect(sizeQuestion({category: 'Palletised goods', packaging: 'Pallets', per_item: true})).toEqual({title: 'Size of one pallet', countLabel: 'How many pallets', countRequired: true})
    expect(sizeQuestion({category: 'Steel racks', packaging: '', per_item: true})).toEqual({title: 'Size of one package', countLabel: 'How many packages', countRequired: true})
  })
  it('asks for the whole load otherwise', () => {
    expect(sizeQuestion({category: 'Packed cartons', packaging: 'Cartons', per_item: false})).toEqual({title: 'Size of the whole load', countLabel: 'Package count — optional', countRequired: false})
  })
  it('follows packaging the customer picked over the preset', () => {
    expect(sizeQuestion({category: 'Packed cartons', packaging: 'Crates', per_item: true}).title).toBe('Size of one package')
    expect(sizeQuestion({category: 'Packed cartons', packaging: '', per_item: true}).title).toBe('Size of one carton')
    expect(sizeQuestion({category: 'Steel racks', packaging: 'Pallets', per_item: true}).title).toBe('Size of one pallet')
  })
  it('reminds only when entered sizes change meaning', () => {
    const furniture = choosePreset('furniture', empty), cartons = choosePreset('cartons', empty), pallets = choosePreset('pallets', empty)
    expect(flipsSize(furniture, cartons, true)).toBe(true)
    expect(flipsSize(cartons, furniture, true)).toBe(true)
    expect(flipsSize(cartons, pallets, true)).toBe(true)
    expect(flipsSize(furniture, cartons, false)).toBe(false)
    expect(flipsSize(furniture, choosePreset('household', empty), true)).toBe(false)
  })
  it('says what the sizes are now for', () => {
    expect(sizeReminder({category: 'Packed cartons', packaging: 'Cartons', per_item: true})).toBe('Check the sizes and count: sizes are now for one carton.')
    expect(sizeReminder({category: 'Furniture', packaging: '', per_item: false})).toBe('Check the sizes and count: sizes are now for the whole load.')
  })
})

it('shows an example that suits the goods', () => {
  expect(descriptionExample('Household goods')).toBe('2 beds, 1 fridge, 12 boxes; second floor, no lift')
  expect(descriptionExample('Steel racks')).toBe(descriptionExample(''))
  expect(descriptionExample('')).not.toBe('')
})

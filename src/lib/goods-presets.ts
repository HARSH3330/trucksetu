type Goods = {category: string; packaging: string; per_item: boolean}
type Unit = 'carton' | 'pallet' | 'package'
export type GoodsPreset = {key: string; label: string; category: string; packaging: string; perItem: boolean; unit: Unit; example: string}

const OTHER: GoodsPreset = {key: 'other', label: 'Something else', category: '', packaging: '', perItem: false, unit: 'package', example: '15 exhibition panels, tied in bundles; edges need padding'}

/** Presets are ordinary text in the existing category field. They never carry a weight or size: a guess would match the wrong trucks. */
export const GOODS_PRESETS: GoodsPreset[] = [
  {key: 'household', label: 'Household goods', category: 'Household goods', packaging: '', perItem: false, unit: 'package', example: '2 beds, 1 fridge, 12 boxes; second floor, no lift'},
  {key: 'furniture', label: 'Furniture', category: 'Furniture', packaging: '', perItem: false, unit: 'package', example: '6 office desks and 10 chairs, not dismantled; wrap the corners'},
  {key: 'cartons', label: 'Cartons', category: 'Packed cartons', packaging: 'Cartons', perItem: true, unit: 'carton', example: '80 sealed cartons of garments; keep dry, can be stacked 5 high'},
  {key: 'pallets', label: 'Pallets', category: 'Palletised goods', packaging: 'Pallets', perItem: true, unit: 'pallet', example: '8 wrapped pallets of notebooks; forklift at pickup, do not stack'},
  {key: 'machinery', label: 'Machinery or parts', category: 'Machinery or parts', packaging: '', perItem: false, unit: 'package', example: '1 lathe machine on a wooden base; needs a crane or forklift to load'},
  {key: 'building', label: 'Building material', category: 'Building material', packaging: '', perItem: false, unit: 'package', example: '120 boxes of floor tiles; ground floor, truck can reach the gate'},
  {key: 'bagged', label: 'Bagged goods', category: 'Bagged goods', packaging: 'Other', perItem: false, unit: 'package', example: '200 bags of rice, 25 kg each; keep dry, loaded by hand'},
  OTHER,
]

/** The preset for a stored category; text no preset uses belongs to "Something else". */
export function presetFor(category: string): GoodsPreset | null {
  return category === '' ? null : GOODS_PRESETS.find(preset => preset.category === category) ?? OTHER
}

/** The three fields a preset may change. "Something else" keeps text the customer typed but not another preset's name. */
export function choosePreset(key: string, current: Goods): Goods {
  const preset = GOODS_PRESETS.find(item => item.key === key)
  if (!preset) return {category: current.category, packaging: current.packaging, per_item: current.per_item}
  const typed = preset === OTHER && presetFor(current.category) === OTHER
  return {category: typed ? current.category : preset.category, packaging: preset.packaging, per_item: preset.perItem}
}

/**
 * The button to show as chosen. `typed` is the last text entered under "Something else" ('' once chosen, null if not):
 * while it still matches the form, typing "Furniture store fittings" must not jump to the Furniture preset halfway.
 */
export function selectedPreset(category: string, typed: string | null): string {
  return typed === category ? OTHER.key : presetFor(category)?.key ?? ''
}

// Packaging wins because the customer can change it after choosing a preset.
function unitOf({category, packaging}: Pick<Goods, 'category' | 'packaging'>): Unit {
  if (packaging === '') return presetFor(category)?.unit ?? 'package'
  return GOODS_PRESETS.find(preset => preset.perItem && preset.packaging === packaging)?.unit ?? 'package'
}

export function sizeQuestion(form: Goods): {title: string; countLabel: string; countRequired: boolean} {
  if (!form.per_item) return {title: 'Size of the whole load', countLabel: 'Package count — optional', countRequired: false}
  const unit = unitOf(form)
  return {title: `Size of one ${unit}`, countLabel: `How many ${unit}s`, countRequired: true}
}

/** True when sizes already entered now mean something else. */
export function flipsSize(before: Goods, after: Goods, sizesEntered: boolean): boolean {
  return sizesEntered && sizeQuestion(before).title !== sizeQuestion(after).title
}

export function sizeReminder(form: Goods): string {
  return `Check the sizes and count: sizes are now for ${form.per_item ? `one ${unitOf(form)}` : 'the whole load'}.`
}

/** Placeholder text for "Describe the goods". */
export function descriptionExample(category: string): string {
  return (presetFor(category) ?? OTHER).example
}

import type {VehicleCategory} from './api'

type Sized = {category: string; length: string; width: string; height: string}

const metres = (value: string | null | undefined) => (value == null || value === '' ? null : String(Number(value)))

type Dimensions = Pick<VehicleCategory, 'internal_length_m' | 'internal_width_m' | 'internal_height_m'>

/**
 * Record the chosen truck type and fill its standard inside size; the owner can still correct it to match the RC.
 * A type with no stored size clears the boxes: the previous truck's size must never carry over, because it decides
 * which loads fit.
 */
export function withCategorySizes<T extends Sized>(vehicle: T, category: (Dimensions & Pick<VehicleCategory, 'id'>) | undefined): T {
  if (!category) return vehicle
  const length = metres(category.internal_length_m), width = metres(category.internal_width_m), height = metres(category.internal_height_m)
  if (length === null || width === null || height === null) return {...vehicle, category: category.id, length: '', width: '', height: ''}
  return {...vehicle, category: category.id, length, width, height}
}

/** "3.8 × 1.5 × 1.85 m" for a type with a stored size, otherwise ''. */
export function sizeLabel(category: Dimensions | undefined): string {
  const sides = [metres(category?.internal_length_m), metres(category?.internal_width_m), metres(category?.internal_height_m)]
  return sides.includes(null) ? '' : `${sides.join(' × ')} m`
}

type Ranked = Pick<VehicleCategory, 'max_capacity_tonnes' | 'internal_length_m'>
// Whole metres, so two 32 ft bodies (9.75 m and 9.8 m) tie and fall back to load limit.
const lengthRank = (item: Ranked) => (item.internal_length_m ? Math.round(Number(item.internal_length_m)) : 0)

/** Truck types smallest first: by body length (types with no stored size first), then by load limit. */
export function bySize<T extends Ranked>(types: T[]): T[] {
  return [...types].sort((a, b) => lengthRank(a) - lengthRank(b) || Number(a.max_capacity_tonnes) - Number(b.max_capacity_tonnes))
}

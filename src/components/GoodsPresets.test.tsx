import {renderToStaticMarkup} from 'react-dom/server'
import {describe, expect, it} from 'vitest'
import GoodsPresets from './GoodsPresets'

const render = (category: string) => renderToStaticMarkup(<GoodsPresets category={category} packaging="" per_item={false} sizesEntered onChange={() => {}}/>)
const checked = (html: string) => (html.match(/<input[^>]*type="radio"[^>]*>/g) || []).filter(input => /\schecked=/.test(input))

describe('GoodsPresets', () => {
  it('asks one question with eight buttons and nothing chosen for an empty form', () => {
    const html = render('')
    expect(html).toContain('<legend>Type of goods</legend>')
    expect(html.match(/type="radio"/g)).toHaveLength(8)
    expect(checked(html)).toHaveLength(0)
    expect(html).not.toContain('Goods category')
  })
  it('shows the stored preset as chosen, without the text box', () => {
    const html = render('Packed cartons')
    expect(checked(html)).toHaveLength(1)
    expect(checked(html)[0]).toContain('value="cartons"')
    expect(html).not.toContain('Goods category')
  })
  it('opens an older typed category under Something else with its text kept', () => {
    const html = render('Steel racks')
    expect(checked(html)[0]).toContain('value="other"')
    const input = html.match(/<label>Goods category(<input[^>]*>)<\/label>/)?.[1] || ''
    expect(input).toContain('value="Steel racks"')
    expect(input).toMatch(/\srequired=/)
    expect(input).toMatch(/minlength="2"/i)
    expect(input).toMatch(/maxlength="100"/i)
  })
  it('has a status area that is empty until a preset change affects entered sizes', () => {
    expect(render('Furniture')).toContain('<div role="status"></div>')
  })
})

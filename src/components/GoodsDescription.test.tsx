import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it} from 'vitest'
import source from './DemandWorkspace.tsx?raw'
import composer from './DemandComposer.tsx?raw'
import GoodsDescription from './GoodsDescription'
import type {DemandCargo} from '../lib/demand-types'

const cargo={category:'Furniture',description:'12 wooden wardrobes, wrapped.\nCarry upright.',packaging_type:'Crates'} as DemandCargo

describe('the customer description a truck owner reads before bidding',()=>{
  it('labels the full description and keeps its line breaks',()=>{
    const html=renderToStaticMarkup(<GoodsDescription cargo={cargo}/>)
    expect(html).toContain('Customer&#x27;s description')
    expect(html).toContain('12 wooden wardrobes, wrapped.\nCarry upright.')
    expect(html).toContain('Packaging: Crates')
  })
  it('leaves packaging out when the customer did not choose any',()=>{
    expect(renderToStaticMarkup(<GoodsDescription cargo={{...cargo,packaging_type:null}}/>)).not.toContain('Packaging')
  })
  it('shows customer text as text, never as markup',()=>{
    expect(renderToStaticMarkup(<GoodsDescription cargo={{...cargo,description:'<b>boxes</b>'}}/>)).toContain('&lt;b&gt;boxes')
  })
  it('adds the shared notes, and nothing when there are none',()=>{
    const html=renderToStaticMarkup(<GoodsDescription cargo={cargo} notes={'Truck must have ropes'}/>)
    expect(html).toContain('Other requirements')
    expect(html).toContain('Truck must have ropes')
    expect(renderToStaticMarkup(<GoodsDescription cargo={cargo} notes={null}/>)).not.toContain('Other requirements')
  })
  it('asks to share notes only from the form that says so, and shows them for review',()=>{
    expect(composer).toContain('share_instructions:true')
    expect(composer).toContain('<dt>Other requirements (shown to verified truck owners)</dt>')
    expect(composer).not.toMatch(/special instructions are not shown/)
  })
  it('appears on the load card and again in the bid form',()=>{
    const card=source.slice(source.indexOf('<article className="demand-card" key={item.id}'),source.indexOf('</article>)}{provider&&<MoreLoads'))
    expect(card).toContain('<GoodsDescription cargo={item.cargo}')
    expect(source.slice(source.indexOf('function BidComposer'))).toContain('<GoodsDescription cargo={item.cargo}')
  })
  it('tells the customer that truck owners read it',()=>{
    expect(composer).toContain('Truck owners read this before they bid')
  })
})

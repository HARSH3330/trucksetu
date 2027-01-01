import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import source from './DemandWorkspace.tsx?raw'
import {expect,it} from 'vitest'
import CancelRequirementPanel,{cancelRequirementBody} from './CancelRequirementPanel'
import type {Demand} from '../lib/demand-types'

const item={id:'d1',pickup_city:'Delhi',destination_city:'Bikaner'} as Demand

it('names the requirement and keeps confirm disabled until the person ticks the box',()=>{
  const html=renderToStaticMarkup(<CancelRequirementPanel item={item} revealed={false} onCancelled={()=>{}} onClose={()=>{}}/>)
  expect(html).toContain('Cancel Delhi → Bikaner?')
  expect(html).toMatch(/<button disabled="">Confirm cancellation<\/button>/)
  expect(html).toContain('Keep requirement')
})

it('warns about no refund once contact details were seen, and sends that confirmation',()=>{
  const html=renderToStaticMarkup(<CancelRequirementPanel item={item} revealed onCancelled={()=>{}} onClose={()=>{}}/>)
  expect(html).toContain('gives no refund')
  expect(cancelRequirementBody(true)).toEqual({reason:'Customer confirmed requirement cancellation',confirm_after_reveal:true})
})

it('opens inside the requirement card instead of at the bottom of the page where it was missed',()=>{
  const card=source.slice(source.indexOf('<article className="demand-card" key={item.id}'),source.indexOf('</article>)}{provider&&<MoreLoads'))
  expect(card).toContain('<CancelRequirementPanel')
  expect(source).not.toContain('aria-label="Confirm requirement cancellation"')
})

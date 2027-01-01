import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it} from 'vitest'
import MoreLoads from './MoreLoads'

const show=(props:Partial<Parameters<typeof MoreLoads>[0]>={})=>renderToStaticMarkup(<MoreLoads shown={30} more busy={false} error="" onMore={()=>{}} {...props}/>)
describe('MoreLoads',()=>{
  it('offers the next loads and says how many are shown',()=>{
    expect(show()).toContain('Showing the first 30 open loads.')
    expect(show()).toContain('Show more loads')
  })
  it('says when every load is shown',()=>{
    const html=show({shown:42,more:false})
    expect(html).toContain('All 42 open loads are shown.');expect(html).not.toContain('<button')
  })
  it('stays out of the way of a short list',()=>{expect(show({shown:8,more:false})).toBe('')})
  it('keeps the button after a failure so the owner can try again',()=>{
    const html=show({error:'Could not load more.'})
    expect(html).toContain('role="alert"');expect(html).toContain('Could not load more.');expect(html).toContain('<button')
  })
})

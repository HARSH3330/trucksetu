import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {describe,expect,it} from 'vitest'
import DeleteDocument,{DeleteDocumentForm} from './DeleteDocument'
import kyc from './LiveKYC.tsx?raw'
import customer from './CustomerVerification.tsx?raw'

describe('admin document delete',()=>{
  it('names the document on the button',()=>{
    expect(renderToStaticMarkup(<DeleteDocument label="PAN" path="/x" warning="w" onDeleted={()=>{}}/>)).toContain('aria-label="Delete PAN"')
  })
  it('asks for a reason and explains the effect before deleting',()=>{
    const html=renderToStaticMarkup(<DeleteDocumentForm label="PAN" warning="They must upload a new file." reason="" busy={false} error="" onReason={()=>{}} onConfirm={()=>{}} onCancel={()=>{}}/>)
    expect(html).toContain('They must upload a new file.')
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>Delete PAN/)
    expect(html).toContain('Keep document')
  })
  it('is offered on both admin review queues',()=>{
    expect(kyc).toContain('path={`/kyc/admin/documents/${document.id}/remove`}')
    expect(customer).toContain('path={`/customer-kyc/admin/documents/${d.id}/remove`}')
  })
})

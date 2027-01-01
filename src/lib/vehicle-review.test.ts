import {describe,expect,it} from 'vitest'
import {approvalBlocker,documentDecisionReason} from './vehicle-review'
import documents from '../components/VehicleDocuments.tsx?raw'
import queue from '../components/LiveVehicleReview.tsx?raw'

const ready={missing_accepted_documents:[] as string[],awaiting_review_documents:[] as string[],document_expiries:{rc:'2099-01-01'}}

it('allows approval once every document is accepted and current',()=>{
  expect(approvalBlocker(ready,new Date('2026-11-14'))).toBeNull()
})
it('names the documents that still need accepting before a truck can be approved',()=>{
  expect(approvalBlocker({...ready,missing_accepted_documents:['fitness','rc'],awaiting_review_documents:['fitness','rc']},new Date('2026-11-14')))
    .toBe('Accept these documents under Private document review first: Fitness certificate, Registration certificate.')
})
it('says which documents were never uploaded',()=>{
  expect(approvalBlocker({...ready,missing_accepted_documents:['permit','rc'],awaiting_review_documents:['rc']},new Date('2026-11-14')))
    .toBe('Accept these documents under Private document review first: Registration certificate. Not uploaded yet: Commercial permit.')
})
it('asks for renewal when a document has expired',()=>{
  expect(approvalBlocker({...ready,document_expiries:{rc:'2026-11-01'}},new Date('2026-11-14'))).toBe('Renew expired documents before approval.')
})

describe('documentDecisionReason',()=>{
  it('lets an admin accept a file without typing a reason',()=>{
    expect(documentDecisionReason('accepted','')).toBe('Accepted after manual review by an administrator.')
  })
  it('keeps a typed reason',()=>{
    expect(documentDecisionReason('accepted','  Checked with the RTO.  ')).toBe('Checked with the RTO.')
  })
  it('still needs a real reason to reject or remove',()=>{
    expect(documentDecisionReason('rejected','too short')).toBeNull()
    expect(documentDecisionReason('removed','')).toBeNull()
    expect(documentDecisionReason('rejected','Photo is not readable')).toBe('Photo is not readable')
  })
})

describe('admin truck paper controls',()=>{
  it('never greys out a decision without saying why',()=>{
    expect(documents).not.toContain('disabled={busy||noReason}')
    expect(documents).toContain('role="alert"')
  })
  it('offers admins a replace button on every file and opens files waiting for review',()=>{
    expect(documents).toContain("admin?'Replace file':'Upload renewed file'")
    expect(queue).toContain('<details open={Boolean(item.awaiting_review_documents?.length)}>')
  })
})

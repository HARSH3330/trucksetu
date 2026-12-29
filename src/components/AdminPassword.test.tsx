import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {expect,it} from 'vitest'
import AccountSecurity from './AccountSecurity'
import {PasswordForm,passwordProblem} from './AdminPassword'

const form=(change:object={})=>renderToStaticMarkup(<PasswordForm twoStep={false} busy={false} error="" onChange={()=>{}} {...change}/>)

it('offers admins a password change in place of the recovery email that refuses them',()=>{
  const admin=renderToStaticMarkup(<AccountSecurity close={()=>{}} signedIn admin/>)
  expect(admin).toContain('>Change password</button>')
  expect(admin).not.toContain('Recover password')
  for(const other of [<AccountSecurity close={()=>{}} signedIn/>,<AccountSecurity close={()=>{}} admin/>]){
    const html=renderToStaticMarkup(other)
    expect(html).toContain('>Recover password</button>')
    expect(html).not.toContain('Change password')
  }
})
it('still opens a reset link that an admin follows while signed in',()=>{
  expect(renderToStaticMarkup(<AccountSecurity close={()=>{}} signedIn admin initialMode="reset"/>)).toContain('Password reset token')
})
it('asks for a code only while two-step login is on, and says everyone is signed out',()=>{
  expect(form()).not.toContain('Authenticator or recovery code')
  const html=form({twoStep:true})
  for(const text of ['Current password','New password','Type the new password again','Authenticator or recovery code','signs you out everywhere'])expect(html).toContain(text)
  expect(html.match(/autoComplete="new-password"/g)).toHaveLength(2)
})
it('explains a weak or mistyped password before it is sent',()=>{
  const good='Fictional-Pass-123'
  expect(passwordProblem('Old-Password-123',good,good)).toBe('')
  expect(passwordProblem('Old-Password-123',good,good+'4')).toContain('do not match')
  expect(passwordProblem(good,good,good)).toContain('different')
  for(const weak of ['Short-123','all-lowercase-12345','ALL-UPPERCASE-12345','No-Numbers-In-Here','NoSpecials123456'])expect(passwordProblem('x',weak,weak),weak).toContain('14')
})
it('shows a refusal next to the form',()=>{
  expect(form({error:'Wrong password'})).toMatch(/role="alert"[^>]*>Wrong password/)
})

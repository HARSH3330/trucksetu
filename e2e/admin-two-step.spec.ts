import {createHmac} from 'node:crypto'
import {spawnSync} from 'node:child_process'
import {mkdirSync} from 'node:fs'
import path from 'node:path'
import {expect,test,type Page} from '@playwright/test'
import jsQR from 'jsqr'

const api=(process.env.E2E_API_URL||'').replace(/\/$/,'')
const origin=new URL(process.env.E2E_WEB_URL||'http://127.0.0.1:5197').origin
const password='TwoStepE2E123!Fictional'
const shots=process.env.E2E_SHOTS_DIR
const WRONG_CODE='That code is wrong or was already used. Try the next code from your app, or a recovery code.'
const SETUP_REQUIRED='Set up two-step login in Account help before using admin tools.'
type Role='admin'|'superadmin'|'customer'
type Secret={key:string;recovery:string[];lastStep:number}

let accounts=0
function createAccount(role:Role):string{
  const email=`${role}.two-step.${Date.now()}.${accounts++}@example.com`
  const result=spawnSync(process.env.E2E_PYTHON||'python',[path.resolve('e2e/fixtures/two_step_accounts.py')],{
    cwd:path.resolve('e2e'),input:JSON.stringify({email,password,role,name:'Fictional Tester'}),encoding:'utf8',
    env:{...process.env,PYTHONPATH:path.resolve('backend'),APP_ENV:'test',TRANSIVOX_E2E:'true',DATABASE_URL:process.env.E2E_DATABASE_URL,MIGRATION_DATABASE_URL:process.env.E2E_DATABASE_URL}})
  expect(result.status,result.stderr).toBe(0)
  return email
}

/** RFC 6238, written separately from the server so both sides are checked. */
function totp(key:string,step:number):string{
  const bits=[...key.replace(/\s/g,'')].map(letter=>'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(letter).toString(2).padStart(5,'0')).join('')
  const secret=Buffer.from((bits.match(/.{8}/g)||[]).map(byte=>parseInt(byte,2)))
  const counter=Buffer.alloc(8);counter.writeBigUInt64BE(BigInt(step))
  const digest=createHmac('sha1',secret).update(counter).digest(),offset=digest[19]&15
  return String((digest.readUInt32BE(offset)&0x7fffffff)%1_000_000).padStart(6,'0')
}
const currentStep=()=>Math.floor(Date.now()/30_000)
/** What the phone shows now, waiting for the next code when this one is spent. */
async function freshCode(secret:Secret):Promise<string>{
  while(currentStep()<=secret.lastStep)await new Promise(resolve=>setTimeout(resolve,500))
  secret.lastStep=currentStep()
  return totp(secret.key,secret.lastStep)
}
function wrongCode(secret:Secret):string{
  const near=[-2,-1,0,1,2].map(offset=>totp(secret.key,currentStep()+offset))
  return ['000000','111111','222222','333333','444444','555555'].find(code=>!near.includes(code))!
}

/** Fails on any script error, and on any failed request the test did not list as expected. */
function watch(page:Page){
  const problems:string[]=[],expected:string[]=['401 /auth/session/refresh']
  page.on('pageerror',error=>problems.push(`script error: ${error.message}`))
  page.on('console',message=>{
    if(message.type()!=='error')return
    const failed=/Failed to load resource: .*status of (\d+)/.exec(message.text())
    const route=`${failed?.[1]} ${message.location().url.replace(api,'').split('?')[0]}`
    if(failed&&expected.some(item=>route===item||(item.endsWith('*')&&route.startsWith(item.slice(0,-1)))))return
    problems.push(`${message.text()} (${message.location().url})`)
  })
  return {allow:(...items:string[])=>{expected.push(...items)},check:()=>expect(problems).toEqual([])}
}

async function open(page:Page){
  // Nothing outside this computer is contacted. Fonts get an empty stylesheet so that no request fails.
  await page.route(url=>url.hostname!=='127.0.0.1',route=>route.fulfill({status:200,contentType:'text/css',body:''}))
  await page.goto('/',{waitUntil:'domcontentloaded'})
  await expect(page.getByText('Restoring your session…')).toHaveCount(0)
}
async function submitPassword(page:Page,email:string,typed=password){
  const dialog=page.getByRole('dialog')
  if(!await dialog.isVisible())await page.locator('header').getByRole('button',{name:'Sign in',exact:true}).click()
  await dialog.getByLabel('Email address').fill(email)
  await dialog.getByLabel('Password',{exact:true}).fill(typed)
  await dialog.locator('form').getByRole('button',{name:'Sign in',exact:true}).click()
}
const codeStep=(page:Page)=>page.getByRole('dialog',{name:'Two-step login'}).filter({has:page.getByRole('button',{name:'Close sign in'})})
const security=(page:Page)=>page.getByRole('dialog',{name:/^(Two-step login|Change password|Account recovery & verification)$/}).filter({has:page.getByRole('button',{name:'Close account help'})})
const welcomeBack=(page:Page)=>page.getByRole('dialog',{name:'Welcome back'})
const controlCentre=(page:Page)=>page.getByRole('heading',{name:'Marketplace control centre',exact:true})
const token=(page:Page)=>page.evaluate(()=>sessionStorage.getItem('transivox_access_token')||'')
const adminStatus=async(page:Page)=>{const reply=await page.request.get(`${api}/admin/marketplace-health`,{headers:{Authorization:`Bearer ${await token(page)}`}});return {status:reply.status(),detail:(await reply.json()).detail as string|undefined}}
const hasCookie=async(page:Page)=>(await page.context().cookies(`${api}/auth/session/refresh`)).some(item=>item.name==='transivox_refresh')

/** Scans the QR code as drawn on the page, as a phone camera would. */
async function scanQr(page:Page):Promise<string|undefined>{
  const image=await page.locator('svg.setup-qr').evaluate(async svg=>{
    const picture=new Image();picture.src='data:image/svg+xml,'+encodeURIComponent(new XMLSerializer().serializeToString(svg));await picture.decode()
    const canvas=document.createElement('canvas');canvas.width=canvas.height=416
    const draw=canvas.getContext('2d')!;draw.drawImage(picture,0,0,416,416)
    return [...draw.getImageData(0,0,416,416).data]
  })
  return jsQR(new Uint8ClampedArray(image),416,416)?.data
}
async function openTwoStep(page:Page){
  const menu=page.getByRole('button',{name:'Open navigation'})
  if(await menu.isVisible())await menu.click()
  await page.getByRole('navigation',{name:'Main navigation'}).getByRole('button',{name:'Account help'}).click()
  await security(page).getByRole('button',{name:'Two-step login',exact:true}).click()
}
async function noOverflow(page:Page){
  const wide=await page.evaluate(()=>{
    const faults:string[]=[],root=document.documentElement
    if(root.scrollWidth>root.clientWidth)faults.push(`page ${root.scrollWidth}>${root.clientWidth}`)
    const modal=document.querySelector('[role=dialog]')
    if(modal){
      if(modal.scrollWidth>modal.clientWidth)faults.push(`dialog ${modal.scrollWidth}>${modal.clientWidth}`)
      const box=modal.getBoundingClientRect()
      for(const item of modal.querySelectorAll('*')){const own=item.getBoundingClientRect();if(own.width&&(own.right>box.right+1||own.left<box.left-1))faults.push(`${item.tagName}.${item.className}`)}
    }
    return faults
  })
  expect(wide,'horizontal overflow').toEqual([])
}
async function shoot(page:Page,name:string){
  await noOverflow(page)
  if(!shots)return
  mkdirSync(shots,{recursive:true})
  const size=page.viewportSize()!
  await page.screenshot({path:path.join(shots,`${name}-${size.width}x${size.height}.png`)})
  // Second shot with the dialog at full height, to see what is below the fold.
  const height=await page.evaluate(()=>document.querySelector('[role=dialog]')?.scrollHeight||0)
  if(height>size.height-40){
    await page.setViewportSize({width:size.width,height:height+80})
    await page.screenshot({path:path.join(shots,`${name}-${size.width}-full.png`)})
    await page.setViewportSize(size)
  }
}

/** Two-step login switched on through the real API, for tests that start after setup. */
async function enableByApi(page:Page,email:string):Promise<Secret>{
  const headers={Origin:origin,'X-TransivoX-CSRF':'1'}
  const login=await page.request.post(`${api}/auth/session/login`,{headers,data:{email,password}});expect(login.status()).toBe(200)
  const bearer={Authorization:`Bearer ${(await login.json()).access_token}`}
  const setup=await page.request.post(`${api}/auth/mfa/setup`,{headers:bearer,data:{password}});expect(setup.status()).toBe(200)
  const body=await setup.json(),secret:Secret={key:body.setup_key,recovery:body.recovery_codes,lastStep:currentStep()-2}
  // Spend the previous code, which the server still accepts, so the current one is free for the test.
  // It stops being accepted when the next 30 seconds begin, so never send it just before that.
  const second=()=>Date.now()/1000%30
  while(second()>22)await new Promise(resolve=>setTimeout(resolve,250))
  secret.lastStep=currentStep()-1
  const sentAt=second(),enable=await page.request.post(`${api}/auth/mfa/enable`,{headers:bearer,data:{code:totp(secret.key,secret.lastStep)}})
  expect(enable.status(),`sent at second ${sentAt.toFixed(1)}, answered at ${second().toFixed(1)} of 30`).toBe(200)
  await page.context().clearCookies()
  return secret
}
async function signInWithCode(page:Page,email:string,secret:Secret){
  await submitPassword(page,email)
  await codeStep(page).getByLabel('Authenticator code').fill(await freshCode(secret))
  await codeStep(page).getByRole('button',{name:'Continue'}).click()
  await expect(controlCentre(page)).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
}

for(const role of ['admin','superadmin'] as const)test(`${role} without two-step login is taken to setup and the server refuses admin tools`,async({page})=>{
  const problems=watch(page);problems.allow('403 /*')
  await open(page);await submitPassword(page,createAccount(role))
  await expect(security(page).getByRole('heading',{name:'Two-step login',exact:true})).toBeVisible()
  await expect(security(page).getByText('Set this up to use admin tools.')).toBeVisible()
  await expect(security(page).getByRole('button',{name:'Set up two-step login'})).toBeEnabled()
  expect(await adminStatus(page)).toEqual({status:403,detail:SETUP_REQUIRED})
  await shoot(page,`overview-off-${role}`)
  problems.check()
})

test('an admin who closes setup is told why the Control Centre is unavailable',async({page})=>{
  const problems=watch(page);problems.allow('403 /*')
  await open(page);await submitPassword(page,createAccount('admin'))
  await expect(security(page)).toBeVisible()
  await security(page).getByRole('button',{name:'Close account help'}).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByText('Set up two-step login first',{exact:true})).toBeVisible()
  await expect(page.getByText('Open Account help, then Two-step login. Admin tools work once it is on.')).toBeVisible()
  await expect(page.getByText('This area is not available to customer or provider accounts.')).toHaveCount(0)
  await shoot(page,'control-centre-refused')
  problems.check()
})

test('setup: wrong password keeps the session, recovery codes must be saved, and the shown key turns it on',async({page})=>{
  const problems=watch(page);problems.allow('403 /*','400 /auth/mfa/setup','400 /auth/mfa/enable')
  const email=createAccount('admin')
  await open(page);await submitPassword(page,email)
  const dialog=security(page)
  await dialog.getByLabel('Current password').fill('Not-the-password-1')
  await dialog.getByRole('button',{name:'Set up two-step login'}).click()
  await expect(dialog.getByRole('alert')).toHaveText("We could not confirm it's you. Check your password and try again.")
  await expect(page.locator('header .avatar')).toBeVisible()
  expect(await hasCookie(page)).toBe(true)
  expect((await page.request.get(`${api}/auth/me`,{headers:{Authorization:`Bearer ${await token(page)}`}})).status()).toBe(200)
  await shoot(page,'overview-wrong-password')

  await dialog.getByLabel('Current password').fill(password)
  await dialog.getByRole('button',{name:'Set up two-step login'}).click()
  const key=(await dialog.locator('code').textContent())!
  expect(key).toMatch(/^([A-Z2-7]{4} ){7}[A-Z2-7]{4}$/)
  const scanned=new URL((await scanQr(page))!)
  expect(scanned.protocol+scanned.host).toBe('otpauth:totp')
  expect(decodeURIComponent(scanned.pathname)).toBe(`/TransivoX:${email}`)
  expect(scanned.searchParams.get('secret')).toBe(key.replace(/ /g,''));expect(scanned.searchParams.get('issuer')).toBe('TransivoX')
  await expect(dialog.getByRole('img',{name:'QR code for your authenticator app'})).toBeVisible()
  // With a mouse the link cannot open an app, so it only shows on touch devices.
  await expect(dialog.locator('a[href^="otpauth:"]')).toBeHidden({timeout:3_000})
  const recovery=await dialog.getByRole('list',{name:'Recovery codes'}).getByRole('listitem').allTextContents()
  expect(recovery).toHaveLength(10);expect(new Set(recovery).size).toBe(10)
  for(const code of recovery)expect(code).toMatch(/^([A-Z2-7]{4}-){3}[A-Z2-7]{4}$/)
  const turnOn=dialog.getByRole('button',{name:'Turn on two-step login'})
  await expect(turnOn).toBeDisabled()
  await shoot(page,'setup')
  const secret:Secret={key,recovery,lastStep:0}
  await dialog.getByLabel('Enter the 6-digit code your app shows now').fill(wrongCode(secret))
  await expect(turnOn).toBeDisabled()
  await dialog.getByLabel('I have saved my recovery codes').check()
  await expect(turnOn).toBeEnabled()
  await turnOn.click()
  await expect(dialog.getByRole('alert')).toHaveText('That code is wrong. Check the setup key and enter the current code from your app.')
  await expect(dialog.locator('code')).toHaveText(key)
  await dialog.getByLabel('Enter the 6-digit code your app shows now').fill(await freshCode(secret))
  await shoot(page,'setup-ready')
  await turnOn.click()

  await expect(welcomeBack(page).getByRole('status')).toHaveText('Two-step login is on. Sign in again with your password and a code.')
  await expect(page.locator('header .avatar')).toHaveCount(0)
  expect(await token(page)).toBe('');expect(await hasCookie(page)).toBe(false)
  await shoot(page,'signed-out-after-setup')
  await signInWithCode(page,email,secret)
  problems.check()
})

test('sign-in asks for a code, explains a wrong one, opens the Control Centre and survives a reload',async({page})=>{
  const problems=watch(page);problems.allow('400 /auth/session/mfa/verify')
  const email=createAccount('superadmin'),secret=await enableByApi(page,email)
  await open(page);await submitPassword(page,email)
  const dialog=codeStep(page),field=dialog.getByLabel('Authenticator code')
  await expect(field).toBeFocused()
  expect(await token(page)).toBe('');expect(await hasCookie(page)).toBe(false)
  await shoot(page,'code')
  await field.fill(wrongCode(secret));await page.keyboard.press('Enter')
  await expect(dialog.getByRole('alert')).toHaveText(WRONG_CODE)
  await expect(field).toHaveValue('');await expect(field).toBeFocused()
  expect(await token(page)).toBe('')
  await shoot(page,'code-wrong')
  // A code already spent during setup is refused as well.
  await field.fill(totp(secret.key,secret.lastStep));await page.keyboard.press('Enter')
  await expect(dialog.getByRole('alert')).toHaveText(WRONG_CODE)
  // Apps show the code as "123 456", and pasting that works.
  const right=await freshCode(secret)
  await field.fill(`${right.slice(0,3)} ${right.slice(3)}`);await expect(field).toHaveValue(right);await page.keyboard.press('Enter')
  await expect(controlCentre(page)).toBeVisible();await expect(page.getByRole('dialog')).toHaveCount(0)
  expect((await adminStatus(page)).status).toBe(200);expect(await hasCookie(page)).toBe(true)

  await page.reload()
  await expect(controlCentre(page)).toBeVisible()
  // Without the short-lived token the cookie alone restores a session that has still passed step two.
  await page.evaluate(()=>sessionStorage.removeItem('transivox_access_token'));await page.reload()
  await expect(controlCentre(page)).toBeVisible();await expect(page.getByRole('dialog')).toHaveCount(0)
  expect((await adminStatus(page)).status).toBe(200)
  await noOverflow(page);problems.check()
})

test('a recovery code signs in once',async({page})=>{
  const problems=watch(page);problems.allow('400 /auth/session/mfa/verify')
  const email=createAccount('admin'),secret=await enableByApi(page,email)
  await open(page);await submitPassword(page,email)
  const dialog=codeStep(page),field=dialog.getByLabel('Recovery code')
  await dialog.getByRole('button',{name:'Use a recovery code'}).click()
  await expect(field).toBeFocused()
  await shoot(page,'code-recovery')
  await field.fill(secret.recovery[3].toLowerCase());await dialog.getByRole('button',{name:'Continue'}).click()
  await expect(controlCentre(page)).toBeVisible();await expect(page.getByRole('dialog')).toHaveCount(0)
  await openTwoStep(page)
  await expect(security(page).getByText('9 of 10 recovery codes left.')).toBeVisible()
  await shoot(page,'overview-on')
  await page.keyboard.press('Escape')
  const menu=page.getByRole('button',{name:'Open navigation'});if(await menu.isVisible())await menu.click()
  await page.getByRole('button',{name:'Sign out',exact:true}).filter({visible:true}).first().click()
  await expect(page.getByText('Signed out.',{exact:true})).toBeVisible()
  await submitPassword(page,email)
  await dialog.getByRole('button',{name:'Use a recovery code'}).click()
  await field.fill(secret.recovery[3]);await dialog.getByRole('button',{name:'Continue'}).click()
  await expect(dialog.getByRole('alert')).toHaveText(WRONG_CODE)
  // Kept, so that a typing mistake can be corrected.
  await expect(field).toHaveValue(secret.recovery[3])
  problems.check()
})

test('five wrong codes pause app codes, but a recovery code still signs in',async({page})=>{
  const problems=watch(page);problems.allow('400 /auth/session/mfa/verify','429 /auth/session/mfa/verify')
  const email=createAccount('admin'),secret=await enableByApi(page,email)
  await open(page);await submitPassword(page,email)
  const dialog=codeStep(page),field=dialog.getByLabel('Authenticator code')
  const answer=async(code:string)=>{
    await field.fill(code)
    const reply=page.waitForResponse(response=>response.url().endsWith('/auth/session/mfa/verify')&&response.request().method()==='POST')
    await page.keyboard.press('Enter');const status=(await reply).status()
    await expect(field).toHaveValue('');return status
  }
  for(let attempt=1;attempt<=5;attempt++)expect(await answer(wrongCode(secret)),`attempt ${attempt}`).toBe(400)
  expect(await answer(await freshCode(secret)),'a right code during the pause').toBe(429)
  await expect(dialog.getByRole('alert')).toHaveText('Too many wrong codes. Wait 15 minutes, or use a recovery code.')
  await shoot(page,'code-paused')
  await dialog.getByRole('button',{name:'Use a recovery code'}).click()
  await dialog.getByLabel('Recovery code').fill(secret.recovery[0]);await page.keyboard.press('Enter')
  await expect(controlCentre(page)).toBeVisible();await expect(page.getByRole('dialog')).toHaveCount(0)
  problems.check()
})

test('turning it off needs the password and a code, then asks for setup again',async({page})=>{
  const problems=watch(page);problems.allow('400 /auth/mfa/disable','403 /*')
  const email=createAccount('admin'),secret=await enableByApi(page,email)
  await open(page);await signInWithCode(page,email,secret);await openTwoStep(page)
  const dialog=security(page),turnOff=dialog.getByRole('button',{name:'Turn off two-step login'})
  await expect(dialog.getByText('You cannot use admin tools until it is back on.')).toBeVisible()
  await dialog.getByLabel('Current password').fill('Not-the-password-1')
  await dialog.getByLabel('Authenticator or recovery code').fill(secret.recovery[0]);await turnOff.click()
  await expect(dialog.getByRole('alert')).toContainText('Check your password')
  await dialog.getByLabel('Current password').fill(password)
  await dialog.getByLabel('Authenticator or recovery code').fill(wrongCode(secret));await turnOff.click()
  await expect(dialog.getByRole('alert')).toHaveText(WRONG_CODE)
  await expect(page.locator('header .avatar')).toBeVisible()
  await dialog.getByLabel('Authenticator or recovery code').fill(await freshCode(secret));await turnOff.click()
  await expect(welcomeBack(page).getByRole('status')).toHaveText('Two-step login is off. Sign in again with your password.')
  await shoot(page,'signed-out-after-turning-off')
  expect(await hasCookie(page)).toBe(false)
  await submitPassword(page,email)
  await expect(security(page).getByText('Set this up to use admin tools.')).toBeVisible()
  expect(await adminStatus(page)).toEqual({status:403,detail:SETUP_REQUIRED})
  problems.check()
})

test('an admin changes their password with a code, and the old one stops working',async({page})=>{
  const problems=watch(page);problems.allow('400 /auth/admin-password','401 /auth/session/login')
  const email=createAccount('superadmin'),secret=await enableByApi(page,email),next='Changed-E2E-123-Fictional'
  await open(page);await signInWithCode(page,email,secret)
  const menu=page.getByRole('button',{name:'Open navigation'})
  if(await menu.isVisible())await menu.click()
  await page.getByRole('navigation',{name:'Main navigation'}).getByRole('button',{name:'Account help'}).click()
  const dialog=security(page),save=dialog.getByRole('button',{name:'Change my password'}),alert=dialog.getByRole('alert')
  await expect(dialog.getByRole('heading',{name:'Change password',exact:true})).toBeVisible()
  await expect(dialog.getByRole('button',{name:'Recover password'})).toHaveCount(0)
  const code=dialog.getByLabel('Authenticator or recovery code')
  await dialog.getByLabel('Current password').fill(password)
  await dialog.getByLabel('New password',{exact:true}).fill(next)
  await dialog.getByLabel('Type the new password again').fill(next+'x');await code.fill(wrongCode(secret))
  await shoot(page,'change-password')
  await save.click();await expect(alert).toHaveText('The two new passwords do not match.')
  await dialog.getByLabel('Type the new password again').fill(next);await save.click()
  await expect(alert).toHaveText(WRONG_CODE)
  await code.fill(secret.recovery[0]);await dialog.getByLabel('Current password').fill('Not-the-password-1');await save.click()
  await expect(alert).toContainText('Check your password')
  await expect(page.locator('header .avatar')).toBeVisible()
  await shoot(page,'change-password-refused')
  await dialog.getByLabel('Current password').fill(password);await save.click()
  await expect(welcomeBack(page).getByRole('status')).toHaveText('Password changed. Sign in again with your new password.')
  expect(await hasCookie(page)).toBe(false)
  await submitPassword(page,email)
  await expect(welcomeBack(page).getByRole('alert')).toContainText('Email or password is incorrect')
  await submitPassword(page,email,next)
  await codeStep(page).getByLabel('Authenticator code').fill(await freshCode(secret))
  await codeStep(page).getByRole('button',{name:'Continue'}).click()
  await expect(controlCentre(page)).toBeVisible()
  problems.check()
})

test('a customer signs in with no extra step and is not offered two-step login',async({page})=>{
  const problems=watch(page)
  await open(page);await submitPassword(page,createAccount('customer'))
  await expect(page.locator('header .avatar')).toBeVisible();await expect(page.getByRole('dialog')).toHaveCount(0)
  const menu=page.getByRole('button',{name:'Open navigation'});if(await menu.isVisible())await menu.click()
  await page.getByRole('navigation',{name:'Main navigation'}).getByRole('button',{name:'Account help'}).click()
  await expect(security(page)).toBeVisible()
  await expect(security(page).getByRole('button',{name:'Two-step login',exact:true})).toHaveCount(0)
  await noOverflow(page);problems.check()
})

test('keyboard: focus goes to the sign-in dialog after going back and after the step expires',async({page})=>{
  const problems=watch(page);problems.allow('401 /auth/session/mfa/verify')
  const email=createAccount('admin'),secret=await enableByApi(page,email)
  await open(page);await submitPassword(page,email)
  await codeStep(page).getByRole('button',{name:'Back to sign in'}).focus();await page.keyboard.press('Enter')
  await expect(welcomeBack(page)).toBeVisible();await expect(welcomeBack(page)).toBeFocused()
  await submitPassword(page,email);await expect(codeStep(page).getByLabel('Authenticator code')).toBeFocused()
  // The real server refuses a step that no longer matches the account, exactly as when five minutes have passed.
  await page.route('**/auth/session/mfa/verify',route=>route.request().method()==='POST'
    ?route.continue({postData:JSON.stringify({challenge:'x'.repeat(40),code:'123456'})}):route.continue())
  await codeStep(page).getByLabel('Authenticator code').fill(await freshCode(secret));await page.keyboard.press('Enter')
  await expect(welcomeBack(page).getByRole('alert')).toHaveText('Your sign-in timed out. Enter your email and password again.')
  await expect(welcomeBack(page)).toBeFocused()
  await page.keyboard.press('Escape');await expect(page.getByRole('dialog')).toHaveCount(0)
  problems.check()
})

const focusInside=(page:Page)=>page.evaluate(()=>Boolean(document.querySelector('[role=dialog]')?.contains(document.activeElement)))

test('keyboard: Tab stays inside the code step and Escape closes it, also after an error',async({page})=>{
  const problems=watch(page);problems.allow('400 /auth/session/mfa/verify')
  const email=createAccount('admin'),secret=await enableByApi(page,email)
  await open(page);await submitPassword(page,email)
  await expect(codeStep(page).getByLabel('Authenticator code')).toBeFocused()
  for(let press=0;press<8;press++){await page.keyboard.press('Tab');expect(await focusInside(page),`focus after Tab ${press+1}`).toBe(true)}
  await codeStep(page).getByLabel('Authenticator code').fill(wrongCode(secret));await page.keyboard.press('Enter')
  await expect(codeStep(page).getByRole('alert')).toHaveText(WRONG_CODE)
  await page.keyboard.press('Escape');await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(await token(page)).toBe('')
  problems.check()
})

test('keyboard: focus stays in the setup dialog after a wrong password, and Escape closes it',async({page})=>{
  const problems=watch(page);problems.allow('403 /*','400 /auth/mfa/setup')
  await open(page);await submitPassword(page,createAccount('admin'))
  await security(page).getByLabel('Current password').fill('Not-the-password-1')
  await page.keyboard.press('Tab');await page.keyboard.press('Enter')
  await expect(security(page).getByRole('alert')).toBeVisible()
  expect(await focusInside(page),'focus after the error').toBe(true)
  await page.keyboard.press('Escape');await expect(page.getByRole('dialog')).toHaveCount(0)
  problems.check()
})

test('keyboard: focus moves into the setup steps, and Escape closes them',async({page})=>{
  const problems=watch(page);problems.allow('403 /*')
  await open(page);await submitPassword(page,createAccount('admin'))
  await security(page).getByLabel('Current password').fill(password)
  await page.keyboard.press('Tab');await page.keyboard.press('Enter')
  await expect(security(page).locator('code')).toBeVisible()
  expect(await focusInside(page),'focus once the setup steps show').toBe(true)
  await page.keyboard.press('Escape');await expect(page.getByRole('dialog')).toHaveCount(0)
  problems.check()
})

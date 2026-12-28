import {spawnSync} from 'node:child_process'
import path from 'node:path'
import {expect,test,type Page} from '@playwright/test'

// Run with E2E_ADMIN_ACCESS=true and playwright.admin-two-step.config.ts. Two-step login is not required in this mode.
const api=(process.env.E2E_API_URL||'').replace(/\/$/,'')
const ownerPassword='OwnerE2E123!Fictional'
const helperPassword='HelperE2E123!Fictional'
const REASON='Fictional helper covers office hours'
const NO_ACCESS='Your account does not have access to this.'

let accounts=0
function createAccount(role:'superadmin'|'customer',name:string,password:string):string{
  const email=`${role}.admin-access.${Date.now()}.${accounts++}@example.com`
  const result=spawnSync(process.env.E2E_PYTHON||'python',[path.resolve('e2e/fixtures/two_step_accounts.py')],{
    cwd:path.resolve('e2e'),input:JSON.stringify({email,password,role,name}),encoding:'utf8',
    env:{...process.env,PYTHONPATH:path.resolve('backend'),APP_ENV:'test',TRANSIVOX_E2E:'true',DATABASE_URL:process.env.E2E_DATABASE_URL,MIGRATION_DATABASE_URL:process.env.E2E_DATABASE_URL}})
  expect(result.status,result.stderr).toBe(0)
  return email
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
async function signIn(page:Page,email:string,password:string){
  await page.locator('header').getByRole('button',{name:'Sign in',exact:true}).click()
  const dialog=page.getByRole('dialog')
  await dialog.getByLabel('Email address').fill(email)
  await dialog.getByLabel('Password',{exact:true}).fill(password)
  await dialog.locator('form').getByRole('button',{name:'Sign in',exact:true}).click()
  await expect(page.locator('header .avatar')).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
}
const controlCentre=(page:Page)=>page.getByRole('heading',{name:'Marketplace control centre',exact:true})
const records=(page:Page)=>page.locator('#admin-records')
const row=(page:Page,email:string)=>records(page).locator('.admin-record').filter({hasText:email})
const button=(page:Page,email:string,name:string)=>row(page,email).getByRole('button',{name,exact:true})
const token=(page:Page)=>page.evaluate(()=>sessionStorage.getItem('transivox_access_token')||'')
const call=(page:Page,route:string,bearer:string)=>page.request.get(`${api}${route}`,{headers:{Authorization:`Bearer ${bearer}`}})

/** The Users list is the first tab, so searching by email leaves one row. */
async function findUser(page:Page,email:string){
  await records(page).getByLabel('Search name or email').fill(email)
  await records(page).getByRole('button',{name:'Search',exact:true}).click()
  await expect(records(page).locator('.admin-record')).toHaveCount(1)
  await expect(row(page,email)).toBeVisible()
}
async function rolesOf(page:Page,email:string):Promise<string[]>{
  const reply=await call(page,`/admin/users?q=${encodeURIComponent(email)}`,await token(page))
  expect(reply.status()).toBe(200)
  const {items}=await reply.json() as {items:{email:string;roles:string[]}[]}
  expect(items.map(item=>item.email)).toEqual([email])
  return items[0].roles
}
/** Checks the page and the open form, because a clipped page can hide a form that is too wide. */
async function noSidewaysScroll(page:Page,email:string){
  const faults=await row(page,email).evaluate(record=>{
    const root=document.documentElement,found:string[]=[]
    if(root.scrollWidth>root.clientWidth)found.push(`page ${root.scrollWidth}>${root.clientWidth}`)
    for(const item of [record,...record.querySelectorAll('*')]){
      const box=item.getBoundingClientRect()
      if(box.width&&(box.left<-1||box.right>root.clientWidth+1))found.push(`${item.tagName} ${Math.round(box.left)}-${Math.round(box.right)}`)
    }
    return found
  })
  expect(faults,'sideways scrolling').toEqual([])
}
async function submitForm(page:Page,email:string,name:string,password:string){
  await row(page,email).getByLabel('Reason (kept in the audit log, at least 10 characters)').fill(REASON)
  await row(page,email).getByLabel('Your own password',{exact:true}).fill(password)
  await button(page,email,name).click()
}

test('the owner gives a customer admin access and takes it away again',async({page,browser,baseURL,viewport})=>{
  const helperName='Fictional Helper',owner=createAccount('superadmin','Fictional Owner',ownerPassword)
  const helper=createAccount('customer',helperName,helperPassword),other=createAccount('customer','Fictional Customer',helperPassword)
  const ownerProblems=watch(page)
  await open(page);await signIn(page,owner,ownerPassword)
  await expect(controlCentre(page)).toBeVisible()
  await findUser(page,helper)
  // Proves the button exists for the owner, so its absence for the helper below means something.
  await expect(button(page,helper,'Edit verification')).toBeVisible()
  await button(page,helper,'Give admin access').click()
  await expect(row(page,helper).getByRole('heading',{level:3,name:`Give admin access: ${helperName}`,exact:true})).toBeVisible()
  await noSidewaysScroll(page,helper)

  ownerProblems.allow('400 /admin/users/*')
  await submitForm(page,helper,'Give admin access now','Not-the-password-1')
  await expect(row(page,helper).getByRole('alert')).toHaveText("We could not confirm it's you. Check your password and try again.")
  await noSidewaysScroll(page,helper)
  expect(await rolesOf(page,helper)).toEqual(['customer'])

  await submitForm(page,helper,'Give admin access now',ownerPassword)
  await expect(records(page).getByText(`${helperName} is now an admin. They must sign in again with their email and password.`,{exact:true})).toBeVisible()
  await expect(button(page,helper,'Remove admin access')).toBeVisible()
  expect(await rolesOf(page,helper)).toEqual(['admin','customer'])

  // The helper uses a separate browser session and their own login.
  const context=await browser.newContext({baseURL,viewport})
  try{
    const helperPage=await context.newPage(),helperProblems=watch(helperPage)
    await open(helperPage);await signIn(helperPage,helper,helperPassword)
    await expect(controlCentre(helperPage)).toBeVisible()
    for(const email of [other,helper,owner]){
      await findUser(helperPage,email)
      if(email===other)await expect(button(helperPage,email,'Change account status')).toBeVisible()
      for(const name of ['Give admin access','Remove admin access','Edit verification'])
        await expect(helperPage.getByRole('button',{name,exact:true}),`${name} on ${email}`).toHaveCount(0)
    }
    const helperToken=await token(helperPage)
    expect((await call(helperPage,'/admin/marketplace-health',helperToken)).status()).toBe(200)

    await button(page,helper,'Remove admin access').click()
    await expect(row(page,helper).getByRole('heading',{level:3,name:`Remove admin access: ${helperName}`,exact:true})).toBeVisible()
    await noSidewaysScroll(page,helper)
    helperProblems.allow('401 /*')
    await submitForm(page,helper,'Remove admin access now',ownerPassword)
    await expect(records(page).getByText(`${helperName} is no longer an admin and is signed out everywhere.`,{exact:true})).toBeVisible()
    await expect(button(page,helper,'Give admin access')).toBeVisible()
    expect(await rolesOf(page,helper)).toEqual(['customer'])

    expect((await call(helperPage,'/admin/marketplace-health',helperToken)).status()).toBe(401)
    // The page left open asks for another list and is refused. A background check may have closed it already, so the click may miss.
    await helperPage.getByRole('group',{name:'Record type'}).getByRole('button',{name:'Bookings',exact:true}).click({timeout:5_000}).catch(()=>{})
    await expect(helperPage.getByText('Administrator access required',{exact:true})).toBeVisible()
    await expect(controlCentre(helperPage)).toHaveCount(0)
    await expect(helperPage.locator('header .avatar')).toHaveCount(0)

    // Their normal customer account still works, but the server refuses admin tools.
    helperProblems.allow('403 /admin/*')
    await signIn(helperPage,helper,helperPassword)
    const customerToken=await token(helperPage),me=await call(helperPage,'/auth/me',customerToken)
    expect(me.status()).toBe(200);expect((await me.json()).roles).toEqual(['customer'])
    const refused=await call(helperPage,'/admin/marketplace-health',customerToken)
    expect(refused.status()).toBe(403);expect((await refused.json()).detail).toBe(NO_ACCESS)
    await helperPage.getByRole('button',{name:'Open account dashboard'}).click()
    await expect(helperPage).toHaveURL(/#dashboard$/)
    await expect(helperPage.getByText('Administrator access required',{exact:true})).toHaveCount(0)
    helperProblems.check()
  }finally{await context.close()}
  ownerProblems.check()
})

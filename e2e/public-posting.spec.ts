// ALL API answers below are simulated in the browser; people, addresses and sign-ins are fictional.
import {expect,test,type Locator,type Page} from '@playwright/test'

const NOW='2026-12-28T09:00:00+05:30'
const PICKUP='Plot 7, Fictional Lane, Rohini'
const DELIVERY='Shed 3, Imaginary Road, Sector 62'
const NOTE='2 fictional beds and 12 boxes, second floor'
const PICKUP_LABEL='Pickup address — shown to verified truck owners'
const DELIVERY_LABEL='Delivery address — shown to verified truck owners'
const STORE='transivox_guest_requirement'
const PASSWORD='fictional-password-only'

type Call={method:string;path:string;body:any}
type Server={role:'customer'|'provider';verified:boolean;failDraft:boolean;marketplaceDown:boolean;signedIn:boolean;calls:Call[]}

/** The app's error screen must never appear, even if a check happens to pass around it. */
const crashes:string[]=[]
test.beforeEach(()=>{crashes.length=0})
test.afterEach(()=>{expect(crashes,'the app must not crash').toEqual([])})

/** The app, a fixed clock and a pretend server. Nothing leaves the browser except the local app itself. */
async function open(page:Page,options:Partial<Server>={}):Promise<Server>{
  const server:Server={role:'customer',verified:true,failDraft:false,marketplaceDown:false,signedIn:false,calls:[],...options}
  await serve(page,server)
  return server
}
/** Opens the form in `page`. Two tabs can share one pretend server. */
async function serve(page:Page,server:Server){
  page.on('console',message=>{if(message.type()==='error'&&message.text().includes('TransivoX interface error'))crashes.push(message.text())})
  const user=()=>({id:'fictional-'+server.role,full_name:'Fictional Person',email:'person.e2e@example.com',email_verified:server.verified,mobile_verified:false,roles:[server.role]})
  await page.clock.setFixedTime(new Date(NOW))
  // Google fonts, sign-in and Maps, and any other outside host, are blocked.
  await page.route(url=>url.hostname!=='127.0.0.1',route=>route.abort())
  await page.route('**/api/v1/**',route=>{
    const request=route.request(),path=new URL(request.url()).pathname.replace('/api/v1',''),method=request.method()
    if(method==='OPTIONS')return route.fulfill({status:204})
    server.calls.push({method,path,body:method==='GET'?null:request.postDataJSON()})
    const json=(body:unknown,status=200)=>route.fulfill({status,json:body as any})
    if(path==='/auth/session/login'){server.signedIn=true;return json({access_token:'fictional-access',user:user()})}
    if(path==='/auth/session/logout'){server.signedIn=false;return json({})}
    if(path==='/auth/session/refresh'&&server.signedIn)return json({access_token:'fictional-access'})
    if(path==='/marketplace')return server.marketplaceDown?json({detail:'Simulated outage'},500):json({mode:'customer_demands',enabled:true,legacy_provider_operations:false,provider_first_publication_available:false,publication_available:true,checkout_available:false,real_checkout_available:false,fee:{version:'fictional',amount:'70.00',total:'82.60',currency:'INR',basis:'booking',tax_treatment:'additional',tax_amount:'12.60'},driver_assignment:null})
    if(path==='/legal/terms')return json({version:'fictional-terms'})
    if(!server.signedIn)return json({detail:'Not signed in'},401)
    if(path==='/auth/me')return json(user())
    if(path==='/notifications/unread-count')return json({unread_count:0,latest_at:null})
    if(path==='/referrals/mine')return json({enabled:false})
    if(server.role==='customer'){
      if(path==='/customer-kyc/me')return json(server.verified?{status:'verified'}:null)
      if(path==='/demands/drafts'&&method==='POST')return server.failDraft?json({detail:'Simulated failure'},500):json({id:'fictional-draft',version:1},201)
      if(path.startsWith('/demands/drafts/')&&method==='PUT')return json({id:'fictional-draft',version:2})
      if(path==='/demands'&&method==='POST')return json({id:'fictional-demand'},201)
      if(['/demands/mine','/demands/drafts','/demand-selections/mine','/connection-credits/mine'].includes(path))return json([])
    }
    return json({detail:'Not available in this simulation'},404)
  })
  await page.goto('/#ship',{waitUntil:'domcontentloaded'})
  // The first load compiles the app.
  await expect(page.getByRole('heading',{level:1,name:'Post a transport requirement'})).toBeVisible({timeout:90_000})
}

const sent=(server:Server,method:string,path:string)=>server.calls.filter(call=>call.method===method&&call.path===path)
/** Anything that would create, change or publish a requirement. */
const writes=(server:Server)=>server.calls.filter(call=>call.method!=='GET'&&call.path.startsWith('/demands'))
const stored=(page:Page)=>page.evaluate(()=>JSON.stringify({...sessionStorage}))
const choice=(page:Page,question:string,answer:RegExp)=>page.getByRole('group',{name:question}).getByRole('radio',{name:answer})
const button=(page:Page,name:string)=>page.getByRole('main').getByRole('button',{name,exact:true})
async function step(page:Page,name:string){
  const heading=page.getByRole('heading',{level:2,name,exact:true})
  await expect(heading).toBeVisible()
  return heading
}
/** After moving to a step, its heading has focus and nothing, such as the sticky header, covers it. */
async function headingInView(heading:Locator){
  await expect(heading).toBeFocused()
  await expect.poll(()=>heading.evaluate(element=>{const box=element.getBoundingClientRect(),top=document.elementFromPoint(box.left+10,box.top+box.height/2);return top===element||element.contains(top)}),{message:'step heading is visible, not hidden behind the header'}).toBe(true)
}

async function fillRoute(page:Page){
  await page.getByLabel(PICKUP_LABEL,{exact:true}).fill(PICKUP)
  await page.getByLabel('Pickup city or area',{exact:true}).fill('Delhi')
  await page.getByLabel(DELIVERY_LABEL,{exact:true}).fill(DELIVERY)
  await page.getByLabel('Delivery city or area',{exact:true}).fill('Noida')
  await choice(page,'Pickup day',/^Tomorrow/).check()
  await choice(page,'Pickup time',/^Morning/).check()
  await choice(page,'Deliver by',/^Next day/).check()
}
async function fillGoods(page:Page){
  await choice(page,'Type of goods',/^Household goods/).check()
  await page.getByLabel(/^Describe the goods/).fill(NOTE)
  for(const [label,value] of [['Total weight','850'],['Length (metres)','3'],['Width (metres)','1.8'],['Height (metres)','2']])await page.getByLabel(label,{exact:true}).fill(value)
}
async function fillAll(page:Page){
  await fillRoute(page);await button(page,'Continue').click();await step(page,'What are you moving?')
  await fillGoods(page);await button(page,'Continue').click();await step(page,'Review your requirement')
}
async function signIn(page:Page){
  const dialog=page.getByRole('dialog')
  await expect(dialog.getByText('Sign in or create an account to save your load.',{exact:true})).toBeVisible()
  await dialog.getByLabel('Email address').fill('person.e2e@example.com')
  await dialog.getByLabel('Password',{exact:true}).fill(PASSWORD)
  await dialog.locator('form').getByRole('button',{name:'Sign in',exact:true}).click()
  await expect(dialog).toHaveCount(0)
}
async function signOut(page:Page){
  const header=page.locator('header'),menu=header.getByRole('button',{name:'Open navigation'})
  if(await menu.isVisible())await menu.click()
  await header.getByRole('button',{name:'Sign out',exact:true}).filter({visible:true}).first().click()
  await expect(header.getByRole('button',{name:'Sign in',exact:true})).toBeVisible()
}
async function noSidewaysScroll(page:Page){
  expect(await page.evaluate(()=>document.documentElement.scrollWidth-window.innerWidth),'page must not scroll sideways').toBeLessThanOrEqual(0)
}
async function tallEnough(targets:Locator,atLeast:number){
  const all=await targets.filter({visible:true}).all()
  expect(all.length).toBeGreaterThanOrEqual(atLeast)
  for(const target of all)expect((await target.boundingBox())!.height,(await target.innerText()).replace(/\s+/g,' ')).toBeGreaterThanOrEqual(44)
}
/** The address may be in this tab's storage only: never in the page address, localStorage or cookies. */
async function addressStaysPrivate(page:Page){
  const places=await page.evaluate(()=>[location.href,JSON.stringify({...localStorage}),document.cookie,JSON.stringify(history.state)].join(' '))
  for(const secret of [PICKUP,DELIVERY,encodeURIComponent(PICKUP),'Fictional'])expect(places).not.toContain(secret)
}

test('a signed-out visitor can complete all three steps and nothing is sent',async({page})=>{
  const server=await open(page)
  await expect(page.getByText('one-time PAN check',{exact:false})).toBeVisible()
  await expect(page.getByText('Pickup Tue 29 Dec',{exact:false})).toHaveCount(0)
  for(const radio of await page.getByRole('radio').all())await expect(radio).not.toBeChecked()
  await fillRoute(page)
  await expect(page.getByText('Pickup Tue 29 Dec, 6 am–12 pm. Deliver by Wed 30 Dec, 9 pm.',{exact:true})).toBeVisible()
  await expect(page.getByRole('checkbox',{name:'My pickup timing is flexible within this window',exact:true})).not.toBeChecked()
  await tallEnough(page.locator('.choice-option'),11);await tallEnough(page.locator('.demand-form button'),3);await noSidewaysScroll(page)
  await button(page,'Continue').click();await headingInView(await step(page,'What are you moving?'))
  await fillGoods(page)
  await tallEnough(page.locator('.choice-option'),8);await tallEnough(page.locator('.demand-form button'),3);await noSidewaysScroll(page)
  await button(page,'Continue').click();await headingInView(await step(page,'Review your requirement'))
  const review=page.locator('.demand-review')
  for(const text of [PICKUP,DELIVERY,'Household goods: '+NOTE,'850 kg','3 × 1.8 × 2 m for the whole load'])await expect(review).toContainText(text)
  await expect(button(page,'Sign in to continue')).toBeEnabled()
  await expect(page.getByRole('button',{name:/publish/i})).toHaveCount(0)
  await expect(button(page,'Save draft')).toHaveCount(0)
  await expect(page.getByRole('checkbox')).toHaveCount(0)
  await tallEnough(page.locator('.demand-form button'),3);await noSidewaysScroll(page)
  await button(page,'Sign in to continue').click()
  await expect(page.getByRole('dialog')).toContainText('Sign in or create an account to save your load.')
  await noSidewaysScroll(page)
  await page.getByRole('button',{name:'Close sign in',exact:true}).click()
  await expect(review).toContainText(PICKUP)
  expect(writes(server),'nothing is saved or published before sign-in').toEqual([])
  await addressStaysPrivate(page)
})

test('Save draft before sign-in asks for sign-in and sends nothing',async({page})=>{
  const server=await open(page)
  await page.getByLabel('Pickup city or area',{exact:true}).fill('Delhi')
  await button(page,'Save draft').click()
  await expect(page.getByRole('dialog')).toContainText('Sign in or create an account to save your load.')
  expect(writes(server)).toEqual([])
})

test('a refresh keeps the entries and the step, until they are 24 hours old',async({page})=>{
  const server=await open(page)
  await fillRoute(page);await button(page,'Continue').click();await step(page,'What are you moving?');await fillGoods(page)
  await page.reload({waitUntil:'domcontentloaded'})
  await step(page,'What are you moving?')
  await expect(choice(page,'Type of goods',/^Household goods/)).toBeChecked()
  await expect(page.getByLabel(/^Describe the goods/)).toHaveValue(NOTE)
  await expect(page.getByLabel('Length (metres)',{exact:true})).toHaveValue('3')
  await button(page,'Back').click()
  await expect(page.getByLabel(PICKUP_LABEL,{exact:true})).toHaveValue(PICKUP)
  await expect(choice(page,'Pickup day',/^Tomorrow/)).toBeChecked()
  await expect(choice(page,'Pickup time',/^Morning/)).toBeChecked()
  await expect(choice(page,'Deliver by',/^Next day/)).toBeChecked()
  await addressStaysPrivate(page)
  await page.clock.setFixedTime(new Date('2026-12-29T09:01:00+05:30'))
  await page.reload({waitUntil:'domcontentloaded'})
  await step(page,'Where and when?')
  await expect(page.getByLabel(PICKUP_LABEL,{exact:true})).toHaveValue('')
  expect(await stored(page)).not.toContain('Fictional')
  expect(writes(server)).toEqual([])
})

test('signing in saves one draft, reopens the same step, and publishing still needs the review tick',async({page})=>{
  const server=await open(page)
  await fillAll(page)
  expect(await stored(page)).toContain(PICKUP)
  await button(page,'Sign in to continue').click();await signIn(page)
  await expect(page.getByText('Your load is saved as a draft. Check it, then publish when you are ready.',{exact:true})).toBeVisible()
  await step(page,'Review your requirement')
  await expect(page.locator('.demand-review')).toContainText(PICKUP)
  // Allow time for a second, unwanted save: development mode runs effects twice.
  await page.waitForTimeout(700)
  const drafts=sent(server,'POST','/demands/drafts')
  expect(drafts).toHaveLength(1)
  expect(drafts[0].body.payload).toMatchObject({pickup_address:PICKUP,destination_address:DELIVERY,pickup_city:'Delhi',destination_city:'Noida',start:'2026-12-29T06:00',end:'2026-12-29T12:00',deadline:'2026-12-30T21:00',category:'Household goods',description:NOTE,weight:'850',weight_unit:'kg',length:'3',width:'1.8',height:'2',per_item:false})
  expect(writes(server),'nothing is published by signing in').toHaveLength(1)
  expect(await stored(page)).not.toContain(PICKUP)
  expect(await page.evaluate(key=>sessionStorage.getItem(key),STORE)).toBeNull()
  await addressStaysPrivate(page);await noSidewaysScroll(page)

  const tick=page.getByRole('checkbox',{name:'I have reviewed these details and want to publish this requirement.',exact:true})
  await expect(tick).not.toBeChecked()
  await button(page,'Publish requirement').click()
  expect(await tick.evaluate((box:HTMLInputElement)=>box.validity.valueMissing)).toBe(true)
  await page.waitForTimeout(300)
  expect(sent(server,'POST','/demands')).toHaveLength(0)
  await tick.check();await button(page,'Publish requirement').click()
  await expect(page.getByText('Requirement published. Truck owners can see it now; verified providers can bid.',{exact:true})).toBeVisible()
  const published=sent(server,'POST','/demands')
  expect(published).toHaveLength(1)
  const body=published[0].body
  // 6 am, 12 pm and 9 pm in India, sent as UTC.
  expect(body).toMatchObject({reviewed:true,draft_id:'fictional-draft',expected_draft_version:1,pickup_date:'2026-12-29',earliest_pickup_at:'2026-12-29T00:30:00.000Z',latest_pickup_at:'2026-12-29T06:30:00.000Z',delivery_deadline_at:'2026-12-30T15:30:00.000Z',pickup_address:PICKUP,destination_address:DELIVERY})
  expect(body.cargo).toMatchObject({category:'Household goods',description:NOTE,weight_tonnes:'0.850',length_m:'3',width_m:'1.8',height_m:'2',packages:null,packaging_type:null,dimensions_are_per_package:false})
  const [start,end,deadline]=[body.earliest_pickup_at,body.latest_pickup_at,body.delivery_deadline_at].map(value=>new Date(value).getTime())
  expect(start).toBeLessThan(end);expect(end).toBeLessThanOrEqual(deadline)
})

test('an unverified customer gets a draft but cannot publish',async({page})=>{
  const server=await open(page,{verified:false})
  await fillAll(page);await button(page,'Sign in to continue').click();await signIn(page)
  await expect(page.getByText('Your load is saved as a draft.',{exact:false})).toBeVisible()
  await page.getByRole('checkbox',{name:/^I have reviewed these details/}).check()
  await expect(page.getByRole('alert')).toContainText('You cannot post this requirement yet.')
  // Each reason reads as a line, not one word per line in the narrow icon column.
  expect((await page.locator('.publish-blocked .readiness-list li').first().boundingBox())!.height).toBeLessThan(50)
  await expect(button(page,'Verify to publish')).toBeDisabled()
  await expect(button(page,'Publish requirement')).toHaveCount(0)
  expect(sent(server,'POST','/demands/drafts')).toHaveLength(1)
  expect(sent(server,'POST','/demands')).toHaveLength(0)
})

test('a failed save keeps the entries, survives a refresh and can be retried',async({page})=>{
  const server=await open(page,{failDraft:true})
  await fillAll(page);await button(page,'Sign in to continue').click();await signIn(page)
  await expect(page.getByText('Your load could not be saved to your account.',{exact:false})).toBeVisible()
  await expect(page.locator('.demand-review')).toContainText(PICKUP)
  expect(await stored(page)).toContain(PICKUP)
  expect(sent(server,'POST','/demands/drafts')).toHaveLength(1)
  // A refresh tries the save once more; it still fails and the entries are still there.
  await page.reload({waitUntil:'domcontentloaded'})
  await expect(page.getByText('Your load could not be saved to your account.',{exact:false})).toBeVisible()
  await step(page,'Review your requirement')
  await expect(page.locator('.demand-review')).toContainText(PICKUP)
  expect(sent(server,'POST','/demands/drafts')).toHaveLength(2)
  server.failDraft=false
  await button(page,'Try saving again').click()
  await expect(page.getByText('Your load is saved as a draft.',{exact:false})).toBeVisible()
  const drafts=sent(server,'POST','/demands/drafts')
  expect(drafts).toHaveLength(3)
  expect(drafts[2].body.payload).toEqual(drafts[0].body.payload)
  expect(await stored(page)).not.toContain(PICKUP)
  expect(sent(server,'POST','/demands')).toHaveLength(0)
})

test('a truck owner signing in sends no draft and can clear the entries',async({page})=>{
  const server=await open(page,{role:'provider'})
  await fillAll(page);await button(page,'Sign in to continue').click();await signIn(page)
  await expect(page.getByRole('heading',{level:1,name:'Customer account required',exact:true})).toBeVisible()
  await page.waitForTimeout(500)
  expect(writes(server)).toEqual([])
  expect(await stored(page),'kept for a customer sign-in').toContain(PICKUP)
  await noSidewaysScroll(page)
  await button(page,'Clear form').click()
  await expect(button(page,'Clear form')).toHaveCount(0)
  expect(await stored(page)).not.toContain(PICKUP)
})

test('Clear form asks first, then empties everything',async({page})=>{
  const server=await open(page)
  await expect(button(page,'Clear form')).toHaveCount(0)
  await fillRoute(page);await button(page,'Continue').click();await step(page,'What are you moving?')
  await button(page,'Clear form').click();await expect(button(page,'Keep it')).toBeFocused()
  await button(page,'Keep it').click();await expect(button(page,'Clear form')).toBeFocused()
  expect(await stored(page)).toContain(PICKUP)
  await button(page,'Clear form').click();await button(page,'Yes, clear form').click()
  await expect(await step(page,'Where and when?')).toBeFocused()
  for(const label of [PICKUP_LABEL,DELIVERY_LABEL,'Pickup city or area','Delivery city or area'])await expect(page.getByLabel(label,{exact:true})).toHaveValue('')
  for(const radio of await page.getByRole('radio').all())await expect(radio).not.toBeChecked()
  expect(await page.evaluate(key=>sessionStorage.getItem(key),STORE)).toBeNull()
  await page.reload({waitUntil:'domcontentloaded'})
  await expect(page.getByLabel(PICKUP_LABEL,{exact:true})).toHaveValue('')
  expect(writes(server)).toEqual([])
})

test('signing out removes entries that were not saved to the account',async({page})=>{
  const server=await open(page,{failDraft:true})
  await fillAll(page);await button(page,'Sign in to continue').click();await signIn(page)
  await expect(button(page,'Try saving again')).toBeVisible()
  expect(await stored(page)).toContain(PICKUP)
  await signOut(page)
  expect(await stored(page)).not.toContain(PICKUP)
  await page.goto('/#ship',{waitUntil:'domcontentloaded'})
  await step(page,'Where and when?')
  await expect(page.getByLabel(PICKUP_LABEL,{exact:true})).toHaveValue('')
  await page.waitForTimeout(300)
  expect(await stored(page)).not.toContain(PICKUP)
  expect(sent(server,'POST','/demands')).toHaveLength(0)
})

test('a truck owner signing out keeps the entries, and the customer who signs in next gets exactly one draft',async({page})=>{
  const server=await open(page,{role:'provider'})
  await fillAll(page);await button(page,'Sign in to continue').click();await signIn(page)
  await expect(page.getByRole('heading',{level:1,name:'Customer account required',exact:true})).toBeVisible()
  await signOut(page)
  expect(await stored(page)).toContain(PICKUP)
  server.role='customer'
  await page.goto('/#ship',{waitUntil:'domcontentloaded'})
  await step(page,'Review your requirement')
  await button(page,'Sign in to continue').click();await signIn(page)
  await expect(page.getByText('Your load is saved as a draft.',{exact:false})).toBeVisible()
  await page.waitForTimeout(700)
  const drafts=sent(server,'POST','/demands/drafts')
  expect(drafts).toHaveLength(1)
  expect(drafts[0].body.payload).toMatchObject({pickup_address:PICKUP,destination_address:DELIVERY,description:NOTE})
  expect(writes(server)).toHaveLength(1)
  expect(await stored(page)).not.toContain(PICKUP)
})

test('signing out in another tab removes the entries in this tab',async({page,context})=>{
  const server=await open(page,{failDraft:true})
  await fillAll(page);await button(page,'Sign in to continue').click();await signIn(page)
  await expect(button(page,'Try saving again')).toBeVisible()
  expect(await stored(page)).toContain(PICKUP)
  const other=await context.newPage()
  await serve(other,server)
  await expect(other.locator('header .avatar')).toBeVisible()
  await signOut(other)
  await expect(page.locator('header').getByRole('button',{name:'Sign in',exact:true})).toBeVisible()
  await step(page,'Where and when?')
  await expect(page.getByLabel(PICKUP_LABEL,{exact:true})).toHaveValue('')
  await page.waitForTimeout(300)
  expect(await stored(page)).not.toContain(PICKUP)
})

test('the saved message goes once the customer edits, and Save draft updates the same draft',async({page})=>{
  const server=await open(page)
  await fillAll(page);await button(page,'Sign in to continue').click();await signIn(page)
  const message=page.getByText('Your load is saved as a draft.',{exact:false})
  await expect(message).toBeVisible()
  await button(page,'Back').click();await step(page,'What are you moving?');await expect(message).toBeVisible()
  await page.getByLabel('Total weight',{exact:true}).fill('900')
  await expect(message).toHaveCount(0)
  await button(page,'Save draft').click()
  await expect(page.getByText('Draft saved to your account. Resume it from My requirements.',{exact:true})).toBeVisible()
  const updates=sent(server,'PUT','/demands/drafts/fictional-draft')
  expect(updates).toHaveLength(1)
  expect(updates[0].body).toMatchObject({expected_version:1,payload:{weight:'900',pickup_address:PICKUP}})
  expect(sent(server,'POST','/demands/drafts')).toHaveLength(1)
})

test('when publishing settings cannot be loaded the customer is told and can try again',async({page})=>{
  const server=await open(page)
  await fillAll(page);server.marketplaceDown=true
  await button(page,'Sign in to continue').click();await signIn(page)
  await expect(page.getByText('Your load is saved as a draft.',{exact:false})).toBeVisible()
  await expect(page.getByText('Publishing is unavailable right now.',{exact:false})).toBeVisible()
  await expect(button(page,'Publish requirement')).toBeDisabled()
  server.marketplaceDown=false
  await button(page,'Try again').click()
  await expect(page.getByText('Publishing is unavailable right now.',{exact:false})).toHaveCount(0)
  await expect(button(page,'Publish requirement')).toBeEnabled()
  await expect(page.locator('.demand-review')).toContainText(PICKUP)
  expect(sent(server,'POST','/demands/drafts')).toHaveLength(1)
  expect(sent(server,'POST','/demands')).toHaveLength(0)
})

test('dates and goods can be chosen with the keyboard only',async({page})=>{
  await open(page)
  /** Presses Tab until `target` has focus, as a keyboard user would. */
  const tabTo=async(target:Locator)=>{
    for(let presses=0;presses<60;presses++){
      if(await target.evaluate(element=>element===document.activeElement).catch(()=>false))return
      await page.keyboard.press('Tab')
    }
    await expect(target,'reachable with Tab').toBeFocused()
  }
  for(const [label,text] of [[PICKUP_LABEL,PICKUP],['Pickup city or area','Delhi'],[DELIVERY_LABEL,DELIVERY],['Delivery city or area','Noida']]){await tabTo(page.getByLabel(label,{exact:true}));await page.keyboard.type(text)}
  await tabTo(choice(page,'Pickup day',/^Today/));await page.keyboard.press('ArrowDown')
  await expect(choice(page,'Pickup day',/^Tomorrow/)).toBeChecked();await expect(choice(page,'Pickup day',/^Tomorrow/)).toBeFocused()
  const outline=await page.locator('.choice-option',{hasText:/^Tomorrow/}).evaluate(option=>getComputedStyle(option).outlineStyle+' '+getComputedStyle(option).outlineWidth)
  expect(outline,'visible keyboard focus').toBe('solid 3px')
  await tabTo(choice(page,'Pickup time',/^Morning/));await page.keyboard.press('Space')
  await expect(choice(page,'Pickup time',/^Morning/)).toBeChecked()
  await tabTo(choice(page,'Deliver by',/^Same day/));await page.keyboard.press('ArrowDown')
  await expect(choice(page,'Deliver by',/^Next day/)).toBeChecked()
  await tabTo(button(page,'Continue'));await page.keyboard.press('Enter');await step(page,'What are you moving?')
  await tabTo(choice(page,'Type of goods',/^Household goods/));await page.keyboard.press('ArrowDown')
  await expect(choice(page,'Type of goods',/^Furniture/)).toBeChecked();await expect(choice(page,'Type of goods',/^Furniture/)).toBeFocused()
})

test('exact times, a picked date and late slots behave honestly',async({page})=>{
  await open(page)
  await choice(page,'Pickup day',/^Pick a date/).check()
  await page.getByLabel('Pickup date',{exact:true}).fill('2027-01-31')
  await choice(page,'Pickup time',/^Evening/).check();await choice(page,'Deliver by',/^Next day/).check()
  await expect(page.getByText('Deliver by Mon 1 Feb, 9 pm.',{exact:false})).toBeVisible()
  await button(page,'Set exact times').click()
  await expect(page.getByLabel('Earliest pickup — local time',{exact:true})).toHaveValue('2027-01-31T17:00')
  await expect(page.getByLabel('Latest pickup — local time',{exact:true})).toHaveValue('2027-01-31T21:00')
  await expect(page.getByLabel('Delivery deadline — local time',{exact:true})).toHaveValue('2027-02-01T21:00')
  await noSidewaysScroll(page)
  // 11:30 am: the morning slot has only half an hour left.
  await page.clock.setFixedTime(new Date('2026-12-28T11:30:00+05:30'))
  await page.evaluate(()=>sessionStorage.clear());await page.reload({waitUntil:'domcontentloaded'})
  await choice(page,'Pickup day',/^Today/).check()
  await expect(choice(page,'Pickup time',/^Morning/)).toBeDisabled()
  await expect(choice(page,'Pickup time',/^Morning.*Too little time left today/)).toHaveCount(1)
  await expect(page.getByText('Truck owners have little time to bid.',{exact:true})).toBeVisible()
  await expect(page.getByText("PAN is checked by a person, so today's pickup may not be possible.",{exact:true})).toBeVisible()
})

test('goods buttons ask for the right size and never guess one',async({page})=>{
  await open(page)
  await fillRoute(page);await button(page,'Continue').click();await step(page,'What are you moving?')
  const sizes=['Total weight','Length (metres)','Width (metres)','Height (metres)']
  for(const [preset,title,count] of [['Cartons','Size of one carton','How many cartons'],['Pallets','Size of one pallet','How many pallets']] as const){
    await choice(page,'Type of goods',new RegExp('^'+preset)).check()
    await expect(page.getByRole('heading',{name:title,exact:true})).toBeVisible()
    await expect(page.getByLabel(count,{exact:true})).toHaveAttribute('required','')
    for(const label of sizes)await expect(page.getByLabel(label,{exact:true})).toHaveValue('')
  }
  // Sizes already entered now mean something else, so the form says so and changes nothing.
  await choice(page,'Type of goods',/^Cartons/).check()
  for(const [label,value] of [['Length (metres)','1.2'],['Width (metres)','1'],['Height (metres)','1.5'],['How many cartons','6']])await page.getByLabel(label,{exact:true}).fill(value)
  await choice(page,'Type of goods',/^Pallets/).check()
  await expect(page.getByText('Check the sizes and count: sizes are now for one pallet.',{exact:true})).toBeVisible()
  await expect(page.getByLabel('Length (metres)',{exact:true})).toHaveValue('1.2')
  await expect(page.getByLabel('How many pallets',{exact:true})).toHaveValue('6')
  await choice(page,'Type of goods',/^Furniture/).check()
  await expect(page.getByRole('heading',{name:'Size of the whole load',exact:true})).toBeVisible()
  await expect(page.getByLabel('Package count — optional',{exact:true})).not.toHaveAttribute('required','')
  await expect(page.getByLabel('Goods category',{exact:true})).toHaveCount(0)
  await choice(page,'Type of goods',/^Something else/).check()
  await page.getByLabel('Goods category',{exact:true}).fill('Furniture store fittings')
  await expect(choice(page,'Type of goods',/^Something else/)).toBeChecked()
  await noSidewaysScroll(page)
})

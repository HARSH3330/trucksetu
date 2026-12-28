import {randomBytes} from 'node:crypto'
import {existsSync} from 'node:fs'
import path from 'node:path'
import {defineConfig,devices} from '@playwright/test'

// Real local API and PostgreSQL. Needs E2E_DATABASE_URL and E2E_ALLOWED_DATABASE_HOSTS; the
// database is reset, and e2e/safety.ts refuses anything that is not a local transivox_e2e.
const webUrl=process.env.E2E_WEB_URL||='http://127.0.0.1:5197'
const apiUrl=process.env.E2E_API_URL||='http://127.0.0.1:8197/api/v1'
const apiOrigin=new URL(apiUrl).origin
const venv=path.resolve('.venv/Scripts/python.exe')
const python=process.env.E2E_PYTHON||=existsSync(venv)?venv:'python'
const backend=path.resolve('backend')
const outDir='.tmp/admin-two-step-web'
// E2E_ADMIN_ACCESS=true runs admin-access.spec.ts instead, on a server that does not require two-step login.
const adminAccess=process.env.E2E_ADMIN_ACCESS==='true'

export default defineConfig({
  testDir:'./e2e',testMatch:adminAccess?'**/admin-access.spec.ts':'**/admin-two-step.spec.ts',workers:1,retries:0,fullyParallel:false,forbidOnly:!!process.env.CI,
  timeout:240_000,expect:{timeout:30_000},globalSetup:'./e2e/global-setup.ts',outputDir:adminAccess?'test-results/admin-access':'test-results/admin-two-step',reporter:[['list']],
  // Traces and videos would record setup keys and codes, so they stay off.
  use:{...devices['Desktop Chrome'],baseURL:webUrl,trace:'off',video:'off',screenshot:'only-on-failure'},
  projects:[
    {name:'desktop',use:{viewport:{width:1280,height:800}}},
    {name:'mobile',use:{viewport:{width:375,height:812}}},
  ],
  webServer:[
    // Started outside backend/ so its .env (real provider settings) is never loaded.
    {command:`"${python}" -m e2e_server --port ${new URL(apiOrigin).port}`,cwd:'./e2e',url:`${apiOrigin}/health/live`,reuseExistingServer:false,timeout:120_000,env:{
      ...process.env,PYTHONPATH:backend,APP_ENV:'test',TRANSIVOX_E2E:'true',E2E_REAL_AWS:'false',DEBUG:'false',REDIS_REQUIRED:'false',
      DATABASE_URL:process.env.E2E_DATABASE_URL||'',MIGRATION_DATABASE_URL:process.env.E2E_DATABASE_URL||'',
      E2E_API_ORIGIN:apiOrigin,E2E_WEB_URL:webUrl,ALLOWED_ORIGINS:new URL(webUrl).origin,
      E2E_CONTROL_TOKEN:randomBytes(24).toString('hex'),SECRET_KEY:randomBytes(48).toString('hex'),
      ADMIN_MFA_REQUIRED:adminAccess?'false':'true',MFA_ENCRYPTION_KEY:randomBytes(32).toString('base64').replaceAll('+','-').replaceAll('/','_'),
      SUPPORT_CHAT_ENABLED:'true',SMTP_HOST:'',SENTRY_DSN:'',GOOGLE_CLIENT_ID:'',
      // Two people use one address in this test, which could reach the normal 120 requests a minute.
      ...(adminAccess?{RATE_LIMIT_PER_MINUTE:'1000'}:{}),
    }},
    {command:`npx vite build --outDir ${outDir} --emptyOutDir && npx vite preview --outDir ${outDir} --host 127.0.0.1 --port ${new URL(webUrl).port} --strictPort`,url:webUrl,reuseExistingServer:false,timeout:180_000,env:{
      ...process.env,VITE_API_URL:apiUrl,VITE_LEGACY_PROVIDER_MARKETPLACE:'false',VITE_MSG91_WIDGET_ID:'',VITE_MSG91_WIDGET_TOKEN_AUTH:'',VITE_GOOGLE_MAPS_BROWSER_KEY:'',VITE_GOOGLE_MAPS_MAP_ID:'',
    }},
  ],
})

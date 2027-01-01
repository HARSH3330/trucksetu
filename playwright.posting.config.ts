import {defineConfig,devices} from '@playwright/test'

// "Easier posting" journeys. The real app runs on the Vite dev server because React StrictMode runs effects twice
// there, which is what the "exactly one draft" check needs. Every API call is answered inside the browser by the spec,
// and every other host is blocked. VITE_* values are set here so a developer's own .env values are never used.
export default defineConfig({
  testDir:'./e2e',testMatch:'**/public-posting.spec.ts',workers:1,fullyParallel:false,retries:0,timeout:120_000,
  reporter:[['list']],outputDir:'test-results/posting',
  use:{...devices['Desktop Chrome'],baseURL:'http://127.0.0.1:5181',timezoneId:'Asia/Kolkata',locale:'en-IN',trace:'retain-on-failure',screenshot:'only-on-failure'},
  projects:[
    {name:'phone-390',use:{viewport:{width:390,height:844}}},
    {name:'desktop-1440',use:{viewport:{width:1440,height:950}}},
  ],
  webServer:{
    command:'npx vite --host 127.0.0.1 --port 5181 --strictPort',url:'http://127.0.0.1:5181',reuseExistingServer:false,timeout:120_000,
    env:{TRANSIVOX_VITE_CACHE_DIR:'.tmp/vite-posting',VITE_API_URL:'http://127.0.0.1:8000/api/v1',VITE_LEGACY_PROVIDER_MARKETPLACE:'false',VITE_GOOGLE_MAPS_BROWSER_KEY:'',VITE_GOOGLE_MAPS_MAP_ID:'',VITE_MSG91_WIDGET_ID:'',VITE_MSG91_WIDGET_TOKEN_AUTH:'',VITE_SUPPORT_PHONE:'',VITE_SUPPORT_WHATSAPP:''},
  },
})

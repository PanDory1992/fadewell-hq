import assert from 'node:assert/strict';
import {pathToFileURL,fileURLToPath} from 'node:url';
import {join} from 'node:path';
if(!process.argv[2]||!process.argv[3])throw Error('Provide pinned playwright-core directory and Chrome executable');
const {chromium}=await import(pathToFileURL(join(process.argv[2],'index.mjs')).href);
const browser=await chromium.launch({executablePath:process.argv[3],headless:true,chromiumSandbox:true});
try{
  const page=await browser.newPage({viewport:{width:1440,height:900}});const errors=[],requests=[];
  page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>requests.push(r.url()));
  await page.goto(new URL('vinted-center.html',import.meta.url).href);
  await page.getByRole('button',{name:'Kompletny odczyt',exact:true}).click();
  assert.equal(await page.locator('#health').textContent(),'Poprawny');
  await page.getByRole('button',{name:'Odmowa 403',exact:true}).click();
  await page.getByRole('button',{name:'Kompletny odczyt',exact:true}).click();
  assert.equal(await page.locator('#health').textContent(),'403 · blokada');
  await page.getByRole('button',{name:'API Explorer',exact:true}).click();
  assert.equal(await page.locator('#cards button').count(),60);
  await page.locator('#search').fill('checkout_pay');
  assert.equal(await page.locator('#cards button').count(),1);
  await page.locator('#cards button').click();await page.getByRole('button',{name:'Podgląd kontraktu'}).click();
  assert.equal(JSON.parse(await page.locator('#result').textContent()).executed,false);
  assert.equal(errors.length,0);assert(requests.every(x=>x.startsWith('file:')));
  if(process.argv[4])await page.screenshot({path:process.argv[4],fullPage:true});
  await page.setViewportSize({width:390,height:844});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
  console.log('Chrome desktop/mobile UI, all 60 catalog entries, offline mode and test interactions passed');
}finally{await browser.close();}

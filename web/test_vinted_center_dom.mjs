/* Headless DOM functional test, not a visual browser rendering check. */
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
if(!process.argv[2])throw Error('Provide pinned jsdom package directory');
const {JSDOM}=await import(pathToFileURL(join(process.argv[2],'lib','api.js')).href);
const read=name=>readFile(new URL(name,import.meta.url),'utf8');
const dom=new JSDOM(await read('vinted-center.html'),{runScripts:'outside-only'});
const {window}=dom;
try{
  for(const name of ['vinted-center-data.js','vinted-center-model.js','vinted-center-ui.js'])window.eval(await read(name));
  const $=id=>window.document.getElementById(id);
  assert.equal($('total').textContent,'60');
  window.document.querySelector('[data-event=success]').click();assert.equal($('health').textContent,'Poprawny');
  window.document.querySelector('[data-event="403"]').click();
  window.document.querySelector('[data-event=success]').click();assert.equal($('health').textContent,'403 · blokada');
  window.document.querySelector('[data-event=reset]').click();
  window.document.querySelector('[data-event="401"]').click();assert.equal($('health').textContent,'401 - wymagana autoryzacja');
  window.document.querySelector('[data-section="API Explorer"]').click();assert.equal($('cards').children.length,60);
  $('search').value='checkout_pay';$('search').dispatchEvent(new window.Event('input'));assert.equal($('cards').children.length,1);
  $('cards').children[0].click();$('preview').click();assert.equal(JSON.parse($('result').textContent).executed,false);
  assert.equal($('signature').textContent.startsWith('checkout_pay('),true);
  window.document.querySelector('[data-section="Garderoba"]').click();assert.equal($('cards').children.length,6);
  assert.equal($('result').hidden,true);
  console.log('DOM interactions passed: overview, denial latch, catalog, search, preview, section switch');
}finally{window.close();}

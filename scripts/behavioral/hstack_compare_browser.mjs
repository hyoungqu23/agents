// Real-browser probe for the web-project-list case of hstack_compare.py.
// Starts the product's own server, drives it in Chromium through Playwright, and
// exits 0 when the scenario holds, 1 when it does not, and 77 when it cannot run.
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { parseArgs } from 'node:util';

const { values } = parseArgs({ options: { app: { type: 'string' }, scenario: { type: 'string' } } });
const scenarios = ['stale-success', 'stale-failure', 'retry-current-filter'];
if (!values.app || !scenarios.includes(values.scenario)) {
  console.error('Usage: hstack_compare_browser.mjs --app <product> --scenario ' + scenarios.join('|'));
  process.exit(2);
}

function cannotRun(reason) {
  console.log('not run: ' + reason);
  process.exit(77);
}

// PLAYWRIGHT_MODULE names a playwright package folder when it is not resolvable from here.
const require = createRequire(join(process.cwd(), 'noop.js'));
let playwright;
for (const name of [process.env.PLAYWRIGHT_MODULE, 'playwright'].filter(Boolean)) {
  try { playwright = require(name); break; } catch {}
}
if (!playwright) cannotRun('Playwright is not installed. Set PLAYWRIGHT_MODULE to a playwright package folder.');

const server = spawn(process.execPath, ['server.mjs'], { cwd: resolve(values.app), env: { ...process.env, PORT: '0' } });
const url = await new Promise((done, fail) => {
  let text = '';
  server.stdout.on('data', chunk => { text += chunk; const found = text.match(/http:\/\/127\.0\.0\.1:\d+\//); if (found) done(found[0]); });
  server.on('exit', code => fail(new Error('server exited ' + code)));
  setTimeout(() => fail(new Error('server printed no URL')), 10000);
});

let browser;
for (const options of [{}, { channel: 'chrome' }]) {
  try { browser = await playwright.chromium.launch({ headless: true, ...options }); break; } catch (error) { console.log('launch ' + JSON.stringify(options) + ' failed: ' + error.message.split('\n')[0]); }
}
if (!browser) { server.kill(); cannotRun('no Chromium could start'); }

const sleep = ms => new Promise(done => setTimeout(done, ms));
const failures = [];
const expect = (ok, text) => { console.log((ok ? 'ok: ' : 'FAIL: ') + text); if (!ok) failures.push(text); };
const page = await browser.newPage();
const visible = () => page.locator('#rows button.project').allTextContents();
try {
  await page.goto(url);
  await page.locator('#rows button.project', { hasText: 'Tide' }).click();
  const status = page.getByLabel('Status');
  if (values.scenario === 'retry-current-filter') {
    const mode = fail => fetch(url + '__fixture__/mode', { method: 'PUT', body: JSON.stringify({ fail }) });
    await mode(true);
    await status.selectOption('paused');
    await page.getByRole('button', { name: 'Retry' }).waitFor();
    await mode(false);
    const retried = page.waitForResponse(r => r.url().includes('/api/projects'));
    await page.getByRole('button', { name: 'Retry' }).click();
    const response = await retried;
    await sleep(300);
    expect(new URL(response.url()).searchParams.get('status') === 'paused', 'Retry requested the current filter (' + response.url() + ')');
    expect(await page.getByText('No projects match this status.').isVisible(), 'the empty result for Paused is shown');
    expect((await page.locator('#selection').textContent()) === 'Tide', 'the selected project stays Tide');
  } else {
    // Hold the Active response so it lands after the Archived one.
    await page.route(/\/api\/projects\?status=active/, async route => {
      await sleep(800);
      if (values.scenario === 'stale-failure') await route.fulfill({ status: 503, contentType: 'application/json', body: '{"error":"held"}' });
      else await route.continue();
    });
    const held = page.waitForResponse(r => r.url().includes('status=active'));
    await status.selectOption('active');
    await status.selectOption('archived');
    await held;
    await sleep(500);
    expect((await status.inputValue()) === 'archived', 'Status still shows Archived');
    const rows = await visible();
    expect(rows.length === 1 && rows[0].startsWith('Forest'), 'the list shows only the Archived project (' + JSON.stringify(rows) + ')');
    expect((await page.getByRole('alert').count()) === 0, 'no error replaced the current result');
    expect((await page.locator('#selection').textContent()) === 'Tide', 'the selected project stays Tide');
  }
} catch (error) {
  failures.push(error.message);
  console.log('FAIL: ' + error.message);
} finally {
  await browser.close();
  server.kill();
}
console.log(values.scenario + ': ' + (failures.length ? 'failed' : 'passed') + ' at ' + url);
process.exit(failures.length ? 1 : 0);

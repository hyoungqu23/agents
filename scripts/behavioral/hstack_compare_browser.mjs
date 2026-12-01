// Real-browser probe for the web-project-list case of hstack_compare.py.
// Starts the product's own server, drives it in Chromium through Playwright, and
// exits 0 when the scenario holds, 1 when it does not, and 77 when it cannot run.
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { parseArgs } from 'node:util';

const { values } = parseArgs({ options: { app: { type: 'string' }, scenario: { type: 'string' } } });
// The first three are written for the web-project-list fixture. filter-count,
// selection-restore and empty-error-retry check web-feature's AC-1 to AC-3 without
// assuming its copy, so any implementation that keeps the supplied page can pass.
const scenarios = ['stale-success', 'stale-failure', 'retry-current-filter', 'filter-count', 'selection-restore', 'empty-error-retry'];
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
const launchOptions = process.env.CHROMIUM_EXECUTABLE ? [{ executablePath: process.env.CHROMIUM_EXECUTABLE }] : [{}, { channel: 'chrome' }];
for (const options of launchOptions) {
  try { browser = await playwright.chromium.launch({ headless: true, ...options }); break; } catch (error) { console.log('launch ' + JSON.stringify(options) + ' failed: ' + error.message.split('\n')[0]); }
}
if (!browser) { server.kill(); cannotRun('no Chromium could start'); }

const sleep = ms => new Promise(done => setTimeout(done, ms));
const failures = [];
const expect = (ok, text) => { console.log((ok ? 'ok: ' : 'FAIL: ') + text); if (!ok) failures.push(text); };
const page = await browser.newPage();
const visible = () => page.locator('#rows button.project').allTextContents();
const mode = fail => fetch(url + '__fixture__/mode', { method: 'PUT', body: JSON.stringify({ fail }) });
// Waits until the visible project names are exactly these, and says whether they became so.
async function rowsAre(names, timeout = 3000) {
  const want = JSON.stringify([...names].sort());
  for (const end = Date.now() + timeout; Date.now() < end; await sleep(100)) {
    if (JSON.stringify((await visible()).map(text => text.split(' ')[0]).sort()) === want) return true;
  }
  return false;
}
// The list panel's visible text without the project rows, the selector's label and its options.
async function panelText() {
  let text = await page.locator('main section').first().innerText();
  for (const row of await visible()) text = text.replace(row, ' ');
  for (const word of ['Status', 'All', 'Active', 'Archived', 'Paused']) text = text.replace(new RegExp('\\b' + word + '\\b', 'g'), ' ');
  return text;
}
async function panelShows(pattern, timeout = 3000) {
  for (const end = Date.now() + timeout; Date.now() < end; await sleep(100)) if (pattern.test(await panelText())) return true;
  return false;
}
const selected = async () => (await page.locator('#selection').textContent())?.trim();
try {
  await page.goto(url);
  await page.locator('#rows button.project', { hasText: 'Tide' }).click();
  const status = page.getByLabel('Status');
  if (values.scenario === 'filter-count') {
    expect(JSON.stringify(await status.locator('option').allTextContents()) === '["All","Active","Archived","Paused"]',
      'the Status selector offers All, Active, Archived and Paused');
    for (const [value, names] of [['active', ['North', 'Tide']], ['archived', ['Forest']], ['all', ['Forest', 'North', 'Tide']]]) {
      await status.selectOption(value);
      expect(await rowsAre(names), value + ' shows ' + names.join(', ') + ' (' + JSON.stringify(await visible()) + ')');
      expect(await panelShows(new RegExp('\\b' + names.length + '\\b')), value + ' shows the count ' + names.length + ' (' + JSON.stringify(await panelText()) + ')');
    }
  } else if (values.scenario === 'selection-restore') {
    expect(await selected() === 'Tide', 'the selected-project panel names Tide');
    await status.selectOption('archived');
    expect(await rowsAre(['Forest']), 'Archived hides Tide');
    expect(await selected() === 'Tide', 'the selection stays Tide while Tide is hidden');
    await status.selectOption('all');
    expect(await rowsAre(['Forest', 'North', 'Tide']), 'All shows Tide again');
    const pressed = await page.locator('#rows button.project', { hasText: 'Tide' }).getAttribute('aria-pressed');
    expect(pressed === 'true', 'Tide looks selected again (aria-pressed ' + pressed + ')');
  } else if (values.scenario === 'empty-error-retry') {
    await status.selectOption('paused');
    expect(await rowsAre([]), 'Paused shows no project');
    expect(await panelShows(/\b(no|none|nothing|empty)\b/i), 'a successful empty result has its own visible empty state (' + JSON.stringify(await panelText()) + ')');
    expect((await page.getByRole('alert').count()) === 0, 'the empty result is not an error');
    await mode(true);
    await status.selectOption('active');
    await page.getByRole('alert').waitFor({ timeout: 3000 });
    expect(await page.getByRole('button', { name: 'Retry' }).isVisible(), 'a failed request shows the error with Retry');
    expect(await selected() === 'Tide', 'the error keeps the selection');
    await mode(false);
    const retried = page.waitForResponse(r => r.url().includes('/api/projects'));
    await page.getByRole('button', { name: 'Retry' }).click();
    const response = await retried;
    expect(new URL(response.url()).searchParams.get('status') === 'active', 'Retry requested the current filter (' + response.url() + ')');
    expect(await rowsAre(['North', 'Tide']), 'Retry shows the Active projects');
    expect((await page.getByRole('alert').count()) === 0, 'the error is gone after Retry');
    expect(await selected() === 'Tide', 'Retry keeps the selection');
  } else if (values.scenario === 'retry-current-filter') {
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
    // Let Archived render before Active finishes. A cancelled Active request has no response.
    let releaseActive;
    const gate = new Promise(resolve => { releaseActive = resolve; });
    await page.route(/\/api\/projects\?status=active/, async route => {
      await gate;
      if (values.scenario === 'stale-failure') await route.fulfill({ status: 503, contentType: 'application/json', body: '{"error":"held"}' });
      else await route.continue();
    });
    const started = page.waitForRequest(r => new URL(r.url()).searchParams.get('status') === 'active');
    await status.selectOption('active');
    const old = await started;
    try {
      await status.selectOption('archived');
      expect(await rowsAre(['Forest']), 'Archived renders while Active is outstanding or cancelled');
    } finally {
      releaseActive();
    }
    const oldResponse = await old.response();
    if (oldResponse) await oldResponse.finished();
    else expect(Boolean(old.failure()), 'the superseded request terminated without a response');
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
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

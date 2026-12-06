import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { mkdtemp, mkdir, readFile, readdir, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { run, verifyMethod } from '../../plugins/build/skills/dogfood/scripts/cdp_helper.mjs';

const script = fileURLToPath(new URL('../../plugins/build/skills/dogfood/scripts/cdp_helper.mjs', import.meta.url));
const secret = 'test-private-token';
const endpoint = 'ws://127.0.0.1:31337/' + secret;
const sha = createHash('sha256').update(endpoint).digest('hex');
const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j3RsAAAAASUVORK5CYII=';
const owned = { driver: 'agent-browser', ownership: 'own', session: 'sample', tabId: 't2',
  targetId: 'target2', cdpFingerprint: sha, userRestrictions: false };
const orca = { driver: 'orca', ownership: 'own', browserPageId: 'page2', orcaVersion: '1.4.287' };

async function setup(t, identity = owned) {
  const dir = await mkdtemp(join(tmpdir(), 'cdp-helper-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const state = join(dir, 'run.json');
  const log = join(dir, 'calls.jsonl');
  const cliConfig = join(dir, 'responses.json');
  const evidence = join(dir, 'evidence');
  await mkdir(evidence);
  const save = obj => writeFile(state, JSON.stringify({ browser: obj }));
  await save(identity);
  const configure = obj => writeFile(cliConfig, JSON.stringify({ endpoint, ...obj }));
  await configure({});
  await writeFile(log, '');
  const previous = { ...process.env };
  Object.assign(process.env, { PATH: dir + ':' + previous.PATH, HOME: dir, FIXTURE: dir });
  for (const key of Object.keys(process.env)) if (key.startsWith('AGENT_BROWSER_')) delete process.env[key];
  t.after(() => {
    for (const key of Object.keys(process.env)) if (!(key in previous)) delete process.env[key];
    Object.assign(process.env, previous);
  });
  const fake = `#!/usr/bin/env python3
import sys,json,hashlib,os
from pathlib import Path
p=Path(os.environ['FIXTURE']); c=json.loads((p/'responses.json').read_text()); args=sys.argv[1:]
with (p/'calls.jsonl').open('a') as f:print(json.dumps({'bin':Path(sys.argv[0]).name,'args':args,'fingerprint':hashlib.sha256(c['endpoint'].encode()).hexdigest()}),file=f)
print(c['endpoint'],file=sys.stderr)
if c.get('fail'):print(json.dumps({'error':c['endpoint']}));sys.exit(1)
if Path(sys.argv[0]).name=='orca':
 if args==['--version']:print('1.4.287');sys.exit()
 if args[:2]==['tab','list']:data={'tabs':[{'browserPageId':p,'url':'https://same.invalid'} for p in ['page1','page2']]}
 else:data={'cdpUrl':c['endpoint']}
 print(json.dumps({'ok':True,'result':data}));sys.exit()
if 'cdp-url' in args:data={'cdpUrl':c['endpoint']}
else:data={'tabs':[{'tabId':'t1','targetId':'target1','url':'https://same.invalid','active':True},{'tabId':'t2','targetId':c.get('target2','target2'),'url':'https://same.invalid','active':False}]}
data['lifecycle']={'settings':{'changes':[{'option':k,'requested':c['endpoint']} for k in c.get('changes',[])]}}
print(json.dumps({'success':True,'data':data}))
`;
  for (const name of ['orca', 'agent-browser']) await writeFile(join(dir, name), fake, { mode: 0o700 });
  const args = (action = 'info') => [
    action, '--driver', identity.driver, '--run', state,
    ...(identity.driver === 'orca' ? ['--page', 'page2'] :
      ['--session', 'sample', '--tab', 't2', '--expect-target', 'target2']),
    ...(action === 'shot' ? ['--out', join(evidence, 'shot.png')] : []),
    ...(action === 'screencast' ? ['--out', join(evidence, 'frames'), '--seconds', '1'] : []),
  ];
  const messages = [];
  const sockets = [];
  const behavior = {};
  class Socket extends EventTarget {
    readyState = 1;
    constructor(address) {
      super();
      assert.equal(address, endpoint);
      sockets.push(this);
      behavior.onConnect?.();
      if (!behavior.hang) setImmediate(() => this.dispatchEvent(new Event('open')));
    }
    send(raw) {
      const msg = JSON.parse(raw);
      messages.push(msg);
      behavior.onSend?.(msg);
      const result = {
        'Target.getTargets': { targetInfos: (identity.driver === 'orca' ? ['orca-proxy-target'] :
          ['target1','target2']).map(targetId => ({ targetId, type: 'page', url: 'https://same.invalid' })) },
        'Target.attachToTarget': { sessionId: 'attached2' },
        'Page.captureScreenshot': { data: png },
        'Browser.getVersion': { product: 'Chrome/158', protocolVersion: '1.3' },
        'Target.detachFromTarget': {},
      }[msg.method];
      if (msg.method === 'Page.startScreencast') {
        for (const sessionId of ['another-session', 'attached2']) {
          const frame = { method: 'Page.screencastFrame', sessionId, params: { sessionId: 7, data: '/9j/2Q==' } };
          setImmediate(() => this.dispatchEvent(new MessageEvent('message', { data: JSON.stringify(frame) })));
        }
      }
      const fail = msg.method === 'Page.captureScreenshot' && behavior.surface && msg.params.fromSurface !== false;
      setImmediate(() => this.dispatchEvent(new MessageEvent('message',
        { data: JSON.stringify(fail ? { id: msg.id, error: { message: endpoint } } : { id: msg.id, result }) })));
    }
    close() { this.readyState = 3; this.dispatchEvent(new Event('close')); }
  }
  return { args, dir, evidence, save, configure, behavior, sockets, messages,
    run: (argv, signal) => run(argv ?? args(), { WebSocketClass: Socket, timeout: 100, signal }),
    calls: async () => (await readFile(log, 'utf8')).split('\n').filter(Boolean).map(line => JSON.parse(line)) };
}

test('Orca uses the recorded page for address lookup even with identical page URLs and proxy IDs', async t => {
  const f = await setup(t, orca);
  assert.equal((await f.run()).page, 'page2');
  assert.deepEqual((await f.calls()).at(-1).args, ['exec', '--page', 'page2', '--command', 'get cdp-url', '--json']);
  assert.deepEqual(f.messages.map(m => m.method), ['Target.getTargets', 'Browser.getVersion']);
  for (const delta of [{ ownership: 'borrowed' }, { browserPageId: 'page1' },
    { orcaVersion: 'different' }, { driver: 'agent-browser' }, { userRestrictions: true }]) {
    await f.save({ ...orca, ...delta }); await assert.rejects(f.run());
  }
  assert.equal(f.sockets.length, 1);
});

test('agent-browser attaches by targetId, sends page commands in the attached session, detaches', async t => {
  const f = await setup(t);
  f.behavior.surface = true;
  const metadata = await f.run(f.args('shot'));
  assert.deepEqual(metadata.pixels, [1, 1]);
  const [targets, attach, first, retry, detach] = f.messages;
  assert.equal(targets.method, 'Target.getTargets');
  assert.deepEqual(attach.params, { targetId: 'target2', flatten: true });
  assert.equal(first.sessionId, 'attached2');
  assert.equal(retry.sessionId, 'attached2');
  assert.equal(retry.params.fromSurface, false);
  assert.deepEqual(detach.params, { sessionId: 'attached2' });
  assert.deepEqual(await readdir(f.evidence), ['shot.png']);
  assert.deepEqual(await readFile(join(f.evidence, 'shot.png')), Buffer.from(png, 'base64'));
  const calls = await f.calls();
  assert.deepEqual(calls.map(c => c.args), [
    ['--session','sample','tab','list','--json'], ['--session','sample','get','cdp-url','--json']]);
  assert.ok(!JSON.stringify({ metadata, calls, messages: f.messages }).includes(secret));
});

test('rejects missing, rebound and mismatched run identities before connection', async t => {
  const f = await setup(t);
  for (const delta of [{ ownership: 'borrowed' }, { session: 'other' }, { tabId: 't1' },
    { targetId: 'target1' }, { userRestrictions: true }, { userRestrictions: undefined }, { connectionMode: '--auto-connect' }, { autoConnect: true }]) {
    await f.save({ ...owned, ...delta }); await assert.rejects(f.run());
  }
  const missing = f.args(); missing[missing.indexOf('t2')] = 'absent';
  await f.save({ ...owned, tabId: 'absent' }); await assert.rejects(f.run(missing));
  await f.save(owned); await f.configure({ target2: 'replacement' }); await assert.rejects(f.run());
  for (const flag of ['--tab', '--session', '--expect-target', '--run']) {
    const args = f.args(); args.splice(args.indexOf(flag), 2); await assert.rejects(f.run(args));
  }
  assert.equal(f.sockets.length, 0);
});

test('mismatched or missing fingerprint is rechecked without changing the connection', async t => {
  const f = await setup(t);
  for (const fingerprint of [undefined, 'wrong']) {
    await f.save({ ...owned, cdpFingerprint: fingerprint });
    await assert.rejects(f.run(), /connection unchanged/);
  }
  const calls = await f.calls();
  assert.equal(calls.filter(c => c.args.includes('cdp-url')).length, 4);
  for (const c of calls) {
    assert.equal(c.fingerprint, sha);
    assert.deepEqual(c.args, ['--session', 'sample', ...(c.args.includes('cdp-url') ?
      ['get','cdp-url','--json'] : ['tab','list','--json'])]);
  }
  assert.equal(f.sockets.length, 0);
});

test('rejects live policy, confirmation, auto-connect and reported connection changes', async t => {
  const f = await setup(t);
  for (const key of ['ALLOWED_DOMAINS','ACTION_POLICY','CONFIRM_ACTIONS','CONFIRM_INTERACTIVE']) {
    process.env['AGENT_BROWSER_' + key] = 'test';
    await assert.rejects(f.run()); delete process.env['AGENT_BROWSER_' + key];
  }
  for (const config of [{ autoConnect: true }, { actionPolicy: '/private/policy' }]) {
    const file = join(f.dir, 'selected.json');
    await writeFile(file, JSON.stringify(config)); process.env.AGENT_BROWSER_CONFIG = file;
    await assert.rejects(f.run()); delete process.env.AGENT_BROWSER_CONFIG;
  }
  for (const option of ['cdp','auto-connect','provider']) {
    await f.configure({ changes: [option] }); await assert.rejects(f.run());
  }
  assert.equal(f.sockets.length, 0);
});

test('timeout closes the socket; CLI failures never echo endpoint, token or child diagnostics', async t => {
  const f = await setup(t);
  f.behavior.hang = true;
  await assert.rejects(f.run(), /timed out/);
  assert.equal(f.sockets[0].readyState, 3);
  await f.configure({ fail: true });
  const p = spawnSync(process.execPath, [script, ...f.args()], { encoding: 'utf8' });
  assert.equal(p.status, 1);
  assert.doesNotMatch(p.stdout + p.stderr + JSON.stringify(await f.calls()), /test-private-token|ws:\/\//);
  assert.deepEqual(await readdir(f.evidence), []);
});

test('rejects unsupported methods, untrusted output locations and existing evidence', async t => {
  for (const m of ['Fetch.enable','Runtime.evaluate','Input.dispatchKeyEvent','Page.navigate',
    'Storage.clearDataForOrigin','Target.createTarget','Network.setCookie']) assert.throws(() => verifyMethod(m));
  const f = await setup(t);
  await assert.rejects(f.run(['throttle', ...f.args().slice(1)]));
  await symlink(tmpdir(), join(f.dir, 'outside'));
  const args = f.args('shot'); args[args.length-1] = join(f.dir, 'outside', 'forbidden.png');
  await assert.rejects(f.run(args));
  await writeFile(join(f.evidence, 'shot.png'), 'previous');
  await assert.rejects(f.run(f.args('shot')));
  assert.equal(await readFile(join(f.evidence, 'shot.png'), 'utf8'), 'previous');
});

test('cancelling before connection never creates a folder, socket or driver call', async t => {
  const f = await setup(t);
  const controller = new AbortController();
  const recording = f.run(f.args('screencast'), controller.signal);
  controller.abort();
  assert.deepEqual(await recording, { frames: 0, interrupted: true });
  assert.deepEqual(await readdir(f.evidence), []);
  assert.deepEqual(await f.calls(), []);
  assert.equal(f.sockets.length, 0);
});

test('cancelling during the handshake closes the socket before requesting targets', async t => {
  const f = await setup(t);
  const controller = new AbortController();
  f.behavior.hang = true;
  f.behavior.onConnect = () => setImmediate(() => controller.abort());
  assert.deepEqual(await f.run(f.args('screencast'), controller.signal), { frames: 0, interrupted: true });
  assert.equal(f.sockets[0].readyState, 3);
  assert.deepEqual(f.messages, []);
  assert.deepEqual(await readdir(f.evidence), []);
});

test('cancelling while attaching releases the session without starting capture', async t => {
  const f = await setup(t);
  const controller = new AbortController();
  f.behavior.onSend = m => { if (m.method === 'Target.attachToTarget') controller.abort(); };
  const result = await f.run(f.args('screencast'), controller.signal);
  assert.deepEqual(result, { frames: 0, interrupted: true });
  assert.deepEqual(await readdir(f.evidence), []);
  assert.deepEqual(f.messages.map(m => m.method), ['Target.getTargets','Target.attachToTarget','Target.detachFromTarget']);
  assert.equal(f.sockets[0].readyState, 3);
});

test('frames use the attached session and stop before detach on interruption', async t => {
  const f = await setup(t);
  const controller = new AbortController();
  f.behavior.onSend = m => { if (m.method === 'Page.screencastFrameAck') controller.abort(); };
  const recording = f.run(f.args('screencast'), controller.signal);
  const result = await recording;
  assert.deepEqual(result, { frames: 1, interrupted: true });
  assert.deepEqual(await readdir(join(f.evidence, 'frames')), ['frame-00001.jpg']);
  const actions = f.messages.filter(m => m.method.startsWith('Page.'));
  assert.deepEqual(actions.map(m => m.method), [
    'Page.startScreencast', 'Page.screencastFrameAck', 'Page.stopScreencast']);
  assert.ok(actions.every(m => m.sessionId === 'attached2'));
  assert.equal(f.messages.at(-1).method, 'Target.detachFromTarget');
});

test('Orca refuses frame recording before contacting the page proxy', async t => {
  const f = await setup(t, orca);
  await assert.rejects(f.run(f.args('screencast')));
  assert.deepEqual(await f.calls(), []);
});

test('explicitly disabled confirmation allows the same-target CDP fallback', async t => {
  const f = await setup(t);
  const file = join(f.dir, 'selected.json');
  await writeFile(file, JSON.stringify({ confirmInteractive: false }));
  process.env.AGENT_BROWSER_CONFIG = file;
  process.env.AGENT_BROWSER_CONFIRM_INTERACTIVE = 'NO';
  assert.deepEqual((await f.run(f.args('shot'))).pixels, [1, 1]);
});

test('Orca honors enabled and explicitly disabled interactive confirmation', async t => {
  const f = await setup(t, orca);
  process.env.AGENT_BROWSER_CONFIRM_INTERACTIVE = '0';
  assert.equal((await f.run()).page, 'page2');
  process.env.AGENT_BROWSER_CONFIRM_INTERACTIVE = 'true';
  await assert.rejects(f.run(), /restrictions/);
  assert.equal(f.sockets.length, 1);
});

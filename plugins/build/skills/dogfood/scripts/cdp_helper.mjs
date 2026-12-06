import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { lstat, open, readFile, realpath, unlink } from 'node:fs/promises';
import { basename, dirname, isAbsolute, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const wrapper = fileURLToPath(new URL('./agent_browser.sh', import.meta.url));
const allowedMethods = new Set([
  'Browser.getVersion', 'Target.getTargets', 'Target.attachToTarget',
  'Target.detachFromTarget', 'Page.captureScreenshot',
  'Page.startScreencast', 'Page.screencastFrameAck', 'Page.stopScreencast',
]);
const connectionChanges = new Set(['cdp', 'auto-connect', 'profile', 'provider', 'state', 'restore']);
const restrictions = ['ALLOWED_DOMAINS', 'ACTION_POLICY', 'CONFIRM_ACTIONS'];

class ObservationError extends Error {}

function requireThat(condition, message) {
  if (!condition) throw new ObservationError(message);
}

function parse([action, ...argv]) {
  requireThat(['info', 'shot', 'screencast'].includes(action), 'Expected info, shot or screencast.');
  const args = { action };
  for (let i = 0; i < argv.length; i += 2) {
    const flag = argv[i];
    const value = argv[i + 1];
    requireThat(/^--(driver|run|page|session|tab|expect-target|out|seconds)$/.test(flag) &&
      value && !value.startsWith('--') && !(flag.slice(2) in args), 'Invalid helper arguments.');
    args[flag.slice(2)] = value;
  }
  const orca = args.driver === 'orca';
  requireThat(orca || args.driver === 'agent-browser', 'Expected a supported driver.');
  requireThat(args.run && isAbsolute(args.run), 'Expected an absolute run.json path.');
  requireThat(orca ? args.page && !args.session && !args.tab && !args['expect-target'] :
    args.session && args.tab && args['expect-target'] && !args.page, 'Missing or conflicting target identifiers.');
  requireThat(action === 'screencast' ? !orca : !args.seconds, 'Unsupported recording option or driver.');
  if (action === 'screencast') {
    args.seconds = Number(args.seconds ?? 5);
    requireThat(Number.isInteger(args.seconds) && args.seconds >= 1 && args.seconds <= 60,
      'Recording duration must be 1 to 60 seconds.');
  }
  requireThat(action !== 'info' ? args.out && isAbsolute(args.out) : !args.out, 'Invalid image output path.');
  return args;
}

function child(bin, args, privatePipe = false) {
  const result = spawnSync(bin, args, {
    encoding: 'utf8', timeout: 12000, maxBuffer: 8 * 1024 * 1024,
    stdio: privatePipe ? ['ignore', 'pipe', 'pipe', 'pipe'] : ['ignore', 'pipe', 'pipe'],
    env: privatePipe ? { ...process.env, DOGFOOD_ENDPOINT_PIPE: '3' } : process.env,
  });
  requireThat(result.status === 0 && !result.error, 'Driver query failed.');
  return privatePipe ? result.output[3] : result.stdout.trim();
}

function parseRecord(text) {
  try {
    return JSON.parse(text);
  } catch {
    throw new ObservationError('Expected a JSON record from the driver or run file.');
  }
}

function orcaQuery(...args) {
  const response = parseRecord(child('orca', [...args, '--json']));
  requireThat(response.ok === true, 'Orca query failed.');
  return response.result;
}

function endpointOf(value) {
  requireThat(typeof value === 'string' && URL.canParse(value), 'Invalid driver endpoint.');
  const url = new URL(value);
  requireThat(['ws:', 'wss:'].includes(url.protocol) &&
    ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) && !url.username && !url.password,
  'Expected a local browser endpoint.');
  return value;
}

function getEndpoint(args) {
  if (args.driver === 'orca') {
    return endpointOf(orcaQuery('exec', '--page', args.page, '--command', 'get cdp-url').cdpUrl);
  }
  return endpointOf(child(wrapper, ['run', args.session, 'get', 'cdp-url', '--json'], true));
}

function checkTarget(args, recorded) {
  requireThat(recorded?.driver === args.driver && recorded.ownership === 'own', 'An owned target is required.');
  const interactive = (process.env.AGENT_BROWSER_CONFIRM_INTERACTIVE ?? '').toLowerCase();
  const envRestricted = !['', '0', 'false', 'no'].includes(interactive) ||
    restrictions.some(k => 'AGENT_BROWSER_' + k in process.env);
  requireThat(!recorded.userRestrictions && !envRestricted, 'Direct CDP is blocked by user restrictions.');
  if (args.driver === 'orca') {
    requireThat(recorded.browserPageId === args.page && recorded.orcaVersion === child('orca', ['--version']),
      'Orca page or version mismatch.');
    requireThat(orcaQuery('tab', 'list').tabs.some(tab => tab.browserPageId === args.page),
      'Original Orca page is missing.');
    return;
  }
  requireThat(recorded.session === args.session && recorded.tabId === args.tab &&
    recorded.targetId === args['expect-target'], 'Recorded browser target mismatch.');
  requireThat(!recorded.autoConnect && (!recorded.connectionMode || recorded.connectionMode === 'launch'),
    'Direct CDP requires a dedicated launch.');
  requireThat(recorded.userRestrictions === false, 'Missing launch restriction record.');
  const response = parseRecord(child(wrapper, ['run', args.session, 'tab', 'list', '--json']));
  const { dogfood, tabs } = response.data;
  requireThat(response.success && dogfood?.userRestrictions === false &&
    !dogfood.settingsChanged.some(k => connectionChanges.has(k)), 'Policy or connection changed.');
  requireThat(tabs.some(tab => tab.tabId === args.tab && tab.targetId === recorded.targetId),
    'Original agent-browser tab is missing or rebound.');
}

export function verifyMethod(method) {
  requireThat(allowedMethods.has(method), 'CDP method is outside the observation allowlist.');
}

// One outstanding request at a time. A deadline covers the handshake and each
// reply, including a peer that silently stops sending after accepting a socket.
async function connect(endpoint, WebSocketClass, timeout, signal) {
  const socket = new WebSocketClass(endpoint);
  let nextId = 0;
  let onFrame;
  let pending;
  function settle(error, value) {
    if (!pending) return;
    clearTimeout(pending.timer);
    const { resolve, reject } = pending;
    pending = undefined;
    if (error) reject(new ObservationError(error));
    else resolve(value);
  }
  function wait(id) {
    return new Promise((resolve, reject) => {
      pending = { id, resolve, reject, timer: setTimeout(() => settle('CDP timed out.'), timeout) };
    });
  }
  socket.addEventListener('open', () => settle(null, true));
  socket.addEventListener('error', () => settle('CDP connection failed.'));
  socket.addEventListener('close', () => settle('CDP connection closed.'));
  socket.addEventListener('message', event => {
    try {
      const reply = JSON.parse(event.data);
      if (reply.method === 'Page.screencastFrame') onFrame?.(reply);
      if (pending && reply.id === pending.id) settle(reply.error ? 'CDP request failed.' : null, reply.result);
    } catch {
      settle('Invalid CDP response.');
    }
  });
  const opening = wait(0);
  const cancelOpening = () => settle(null, false);
  signal?.addEventListener('abort', cancelOpening, { once: true });
  if (signal?.aborted) cancelOpening();
  try {
    if (!await opening) {
      socket.close();
      return null;
    }
  } catch (error) {
    socket.close();
    throw error;
  } finally {
    signal?.removeEventListener('abort', cancelOpening);
  }
  return {
    async send(method, params = {}, sessionId) {
      verifyMethod(method);
      requireThat(socket.readyState === 1, 'CDP connection closed.');
      const id = ++nextId;
      const result = wait(id);
      try {
        socket.send(JSON.stringify({ id, method, params, sessionId }));
      } catch {
        settle('CDP send failed.');
      }
      return result;
    },
    setFrameHandler(handler) { onFrame = handler; },
    acknowledgeFrame(frame, sessionId) {
      const method = 'Page.screencastFrameAck';
      verifyMethod(method);
      socket.send(JSON.stringify({ id: ++nextId, method, params: { sessionId: frame }, sessionId }));
    },
    close() { socket.close(); },
  };
}

const cancelledBeforeRecording = Object.freeze({ frames: 0, interrupted: true });

async function recordFrames(args, connection, sessionId, signal) {
  if (signal?.aborted) return cancelledBeforeRecording;
  mkdirSync(args.out, { mode: 0o700 });
  let frames = 0;
  let stop;
  const finished = new Promise(resolve => { stop = resolve; });
  let failure;
  const interrupted = () => stop();
  const timer = setTimeout(stop, args.seconds * 1000);
  signal?.addEventListener('abort', interrupted, { once: true });
  connection.setFrameHandler(event => {
    if (event.sessionId !== sessionId || failure || signal?.aborted) return;
    try {
      const bytes = Buffer.from(event.params.data, 'base64');
      requireThat(bytes[0] === 0xff && bytes[1] === 0xd8, 'Invalid JPEG frame.');
      const filename = 'frame-' + String(++frames).padStart(5, '0') + '.jpg';
      writeFileSync(resolve(args.out, filename), bytes, { flag: 'wx', mode: 0o600 });
      connection.acknowledgeFrame(event.params.sessionId, sessionId);
    } catch {
      failure = new ObservationError('Frame recording failed.');
      stop();
    }
  });
  try {
    await connection.send('Page.startScreencast', { format: 'jpeg', quality: 80, maxWidth: 1280 }, sessionId);
    try {
      if (!signal?.aborted) await finished;
    } finally {
      await connection.send('Page.stopScreencast', {}, sessionId);
    }
    if (failure) throw failure;
    requireThat(frames || signal?.aborted, 'No frames arrived.');
    return { frames, interrupted: Boolean(signal?.aborted) };
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', interrupted);
    connection.setFrameHandler(undefined);
  }
}

async function observe(args, connection, signal) {
  if (signal?.aborted) return cancelledBeforeRecording;
  const { targetInfos } = await connection.send('Target.getTargets');
  if (signal?.aborted) return cancelledBeforeRecording;
  let sessionId;
  let target;
  if (args.driver === 'agent-browser') {
    target = targetInfos.find(t => t.type === 'page' && t.targetId === args['expect-target']);
    requireThat(target, 'Original page no longer exists.');
    ({ sessionId } = await connection.send('Target.attachToTarget', { targetId: target.targetId, flatten: true }));
    requireThat(typeof sessionId === 'string' && sessionId, 'CDP attach did not return a session.');
  } else {
    target = targetInfos.find(t => t.type === 'page');
  }
  try {
    if (args.action === 'info') {
      const { product, protocolVersion } = await connection.send('Browser.getVersion', {}, sessionId);
      requireThat(typeof product === 'string' && /^(?:Chrome|HeadlessChrome|Chromium)\/[0-9.]+$/.test(product) &&
        /^[\d.]+$/.test(protocolVersion), 'Unexpected browser version response.');
      return { product, protocolVersion, page: args.page ?? args.tab, type: target?.type };
    }
    if (args.action === 'screencast') return await recordFrames(args, connection, sessionId, signal);
    const shot = params => connection.send('Page.captureScreenshot', { format: 'png', ...params }, sessionId);
    let result;
    try {
      result = await shot({});
    } catch {
      result = await shot({ fromSurface: false });
    }
    const bytes = Buffer.from(result.data, 'base64');
    requireThat(bytes.length > 24 && bytes.subarray(0, 8).equals(Buffer.from('89504e470d0a1a0a', 'hex')),
      'Capture did not return a PNG.');
    return bytes;
  } finally {
    if (sessionId) await connection.send('Target.detachFromTarget', { sessionId });
  }
}

const fingerprint = value => createHash('sha256').update(value).digest('hex');

export async function run(argv, { WebSocketClass = globalThis.WebSocket, timeout = 8000, signal } = {}) {
  const args = parse(argv);
  const recordingSignal = args.action === 'screencast' ? signal : undefined;
  if (recordingSignal?.aborted) return cancelledBeforeRecording;
  const runPath = await realpath(args.run);
  const recorded = parseRecord(await readFile(runPath, 'utf8')).browser;
  let output;
  if (args.out) {
    const parent = await realpath(dirname(args.out));
    const inside = relative(dirname(runPath), parent);
    requireThat(!isAbsolute(inside) && inside !== '..' && !inside.startsWith('..' + sep),
      'Output must be inside the run folder.');
    output = resolve(parent, basename(args.out));
    try {
      await lstat(output);
      throw new ObservationError('Choose a new image path.');
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
  }
  if (recordingSignal?.aborted) return cancelledBeforeRecording;
  checkTarget(args, recorded);
  const endpoint = getEndpoint(args);
  if (args.driver === 'agent-browser' && fingerprint(endpoint) !== recorded.cdpFingerprint) {
    const stable = fingerprint(getEndpoint(args)) === fingerprint(endpoint);
    throw new ObservationError(stable ? 'Fingerprint mismatch; connection unchanged.' : 'Fingerprint mismatch; connection changed.');
  }
  const connection = await connect(endpoint, WebSocketClass, timeout, recordingSignal);
  if (!connection) return cancelledBeforeRecording;
  let result;
  try {
    result = await observe({ ...args, out: output }, connection, recordingSignal);
  } finally {
    connection.close();
  }
  if (args.action !== 'shot') return result;
  const file = await open(output, 'wx', 0o600);
  try {
    await file.writeFile(result);
  } catch (error) {
    await unlink(output);
    throw error;
  } finally {
    await file.close();
  }
  return { sha256: fingerprint(result), pixels: [result.readUInt32BE(16), result.readUInt32BE(20)] };
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const controller = new AbortController();
  const interrupt = () => controller.abort();
  if (process.argv[2] === 'screencast') {
    process.once('SIGINT', interrupt);
    process.once('SIGTERM', interrupt);
  }
  try {
    console.log(JSON.stringify(await run(process.argv.slice(2), { signal: controller.signal })));
    if (controller.signal.aborted) process.exitCode = 130;
  } catch (error) {
    // JSON parser, filesystem and WebSocket errors may quote private input.
    console.error(error instanceof ObservationError ? error.message : 'Cannot read driver response, run record or image path.');
    process.exitCode = 1;
  }
}

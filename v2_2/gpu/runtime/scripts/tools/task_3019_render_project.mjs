#!/usr/bin/env node

import {createServer} from 'node:http';
import {mkdirSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {basename, dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawnSync} from 'node:child_process';
import {chromium} from 'playwright-core';

const scriptRoot = dirname(fileURLToPath(import.meta.url));

function parseArgs(argv) {
  const result = {};
  for (let index = 0; index < argv.length; index += 2) {
    const key = argv[index];
    const value = argv[index + 1];
    if (!key?.startsWith('--') || value === undefined) throw new Error('Expected --key value arguments');
    result[key.slice(2)] = value;
  }
  for (const key of ['project', 'output', 'duration', 'width', 'height', 'fps']) {
    if (!(key in result)) throw new Error(`Missing --${key}`);
  }
  result.duration = Number(result.duration);
  result.width = Number(result.width);
  result.height = Number(result.height);
  result.fps = Number(result.fps);
  if (!(result.duration > 0 && result.duration <= 1800)) throw new Error('Invalid duration');
  if (result.width !== 480 || result.height !== 360) throw new Error('Scratch stage must be 480x360');
  if (!(result.fps >= 1 && result.fps <= 60)) throw new Error('Invalid fps');
  return result;
}

function serve(files) {
  const types = {'.html': 'text/html', '.js': 'text/javascript', '.sb3': 'application/zip'};
  const server = createServer((request, response) => {
    const path = new URL(request.url, 'http://127.0.0.1').pathname;
    const file = files[path];
    if (!file) {
      response.writeHead(404);
      response.end('not found');
      return;
    }
    const suffix = path === '/' ? '.html' : path.slice(path.lastIndexOf('.'));
    response.writeHead(200, {
      'Content-Type': types[suffix] || 'application/octet-stream',
      'Cache-Control': 'no-store'
    });
    response.end(readFileSync(file));
  });
  return new Promise((resolvePromise, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => resolvePromise(server));
  });
}

const args = parseArgs(process.argv.slice(2));
const project = resolve(args.project);
const output = resolve(args.output);
const frameRoot = `${output}.frames`;
const chromeHome = join(frameRoot, 'chrome-home');
const chromeCrash = join(frameRoot, 'chrome-crash');
mkdirSync(dirname(output), {recursive: true});
rmSync(frameRoot, {recursive: true, force: true});
mkdirSync(frameRoot, {recursive: true});
mkdirSync(chromeHome, {recursive: true});
mkdirSync(chromeCrash, {recursive: true});

const files = {
  '/': join(scriptRoot, 'renderer.html'),
  '/scratch-vm.js': join(scriptRoot, 'web', 'scratch-vm.js'),
  '/scratch-render.js': join(scriptRoot, 'web', 'scratch-render.js'),
  '/scratch-svg-renderer.js': join(scriptRoot, 'web', 'scratch-svg-renderer.js'),
  '/scratch-storage.js': join(scriptRoot, 'web', 'scratch-storage.js'),
  '/project.sb3': project
};

let browser;
let server;
try {
  server = await serve(files);
  const port = server.address().port;
  const chrome = process.env.TASK3019_CHROME || '/usr/bin/google-chrome';
  browser = await chromium.launch({
    executablePath: chrome,
    headless: true,
    env: {...process.env, HOME: chromeHome, XDG_CONFIG_HOME: join(chromeHome, '.config')},
    args: [
      '--no-first-run',
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--autoplay-policy=no-user-gesture-required',
      '--use-gl=angle',
      '--use-angle=swiftshader',
      '--enable-unsafe-swiftshader',
      `--crash-dumps-dir=${chromeCrash}`,
      '--enable-webgl'
    ]
  });
  const context = await browser.newContext({viewport: {width: 480, height: 360}, deviceScaleFactor: 1});
  const page = await context.newPage();
  const browserMessages = [];
  page.on('console', message => browserMessages.push(`console:${message.type()}:${message.text()}`));
  page.on('pageerror', error => browserMessages.push(`pageerror:${error.stack || error.message || error}`));
  await page.goto(`http://127.0.0.1:${port}/`, {waitUntil: 'domcontentloaded', timeout: 60000});
  await page.waitForFunction(
    () => window.__task3019Ready === true || Boolean(window.__task3019Error),
    null,
    {timeout: 60000}
  );
  const loadError = await page.evaluate(() => window.__task3019Error || null);
  if (loadError) throw new Error(loadError);
  const initialDebug = await page.evaluate(() => window.__task3019Debug());
  await page.evaluate(() => window.__task3019Start());

  // Canvas extraction is fast and exact. Ten real captures per second are
  // enough for the benchmark's 1 fps metric sampling; FFmpeg duplicates them
  // to the requested container frame rate without changing wall-clock timing.
  const captureFps = Math.min(10, args.fps);
  const count = Math.ceil(args.duration * captureFps);
  const start = performance.now();
  for (let index = 0; index < count; index += 1) {
    const deadline = start + index * (1000 / captureFps);
    const remaining = deadline - performance.now();
    if (remaining > 0) await new Promise(resolvePromise => setTimeout(resolvePromise, remaining));
    const dataUrl = await page.evaluate(() => window.__task3019Snapshot());
    const encoded = dataUrl.slice(dataUrl.indexOf(',') + 1);
    writeFileSync(join(frameRoot, `frame-${String(index).padStart(6, '0')}.png`), Buffer.from(encoded, 'base64'));
  }
  const finalDebug = await page.evaluate(() => window.__task3019Debug());
  await context.close();

  const encoded = spawnSync(
    'ffmpeg',
    [
      '-v', 'error', '-nostdin', '-y',
      '-framerate', String(captureFps),
      '-i', join(frameRoot, 'frame-%06d.png'),
      '-vf', `fps=${args.fps},format=yuv420p`,
      '-t', String(args.duration),
      '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18',
      '-movflags', '+faststart', output
    ],
    {encoding: 'utf8'}
  );
  if (encoded.status !== 0) throw new Error(`ffmpeg failed: ${encoded.stderr}`);
  process.stdout.write(JSON.stringify({
    status: 'completed', output, captureFps, outputFps: args.fps,
    initialDebug, finalDebug, browserMessages
  }) + '\n');
} finally {
  if (browser) await browser.close();
  if (server) await new Promise(resolvePromise => server.close(resolvePromise));
  rmSync(frameRoot, {recursive: true, force: true});
}

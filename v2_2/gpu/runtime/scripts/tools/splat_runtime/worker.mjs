import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';

const root = path.dirname(fileURLToPath(import.meta.url));
const spec = JSON.parse(process.argv[2]);
const html = '<!doctype html><style>html,body{margin:0;overflow:hidden}canvas{display:block}</style><canvas></canvas><script type="module" src="/app.js"></script>';
const server = http.createServer((req, res) => {
    const routes = {'/app.js': [path.join(root, 'dist/app.js'), 'text/javascript'],
        '/model.ply': [spec.asset, 'application/octet-stream']};
    if (req.url === '/') {res.setHeader('Content-Type', 'text/html'); res.end(html);}
    else if (req.url === '/spec') {res.setHeader('Content-Type', 'application/json'); res.end(JSON.stringify(spec));}
    else if (routes[req.url]) {
        const [filename, mime] = routes[req.url];
        res.setHeader('Content-Type', mime);
        res.setHeader('Content-Length', fs.statSync(filename).size);
        fs.createReadStream(filename).pipe(res);
    } else {res.writeHead(404); res.end();}
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
let browser;
try {
    // The desktop display is software-rendered; only ANGLE on Vulkan reaches
    // the NVIDIA GPU, headless or not. Callers check the reported renderer.
    browser = await chromium.launch({
        headless: true,
        executablePath: process.env.SPLAT_RENDER_CHROME || '/opt/google/chrome/chrome',
        args: ['--enable-webgl', '--ignore-gpu-blocklist', '--use-angle=vulkan', '--enable-features=Vulkan'],
    });
    const page = await browser.newPage({viewport: {width: spec.width, height: spec.height}, deviceScaleFactor: 1});
    page.setDefaultTimeout(spec.timeout * 1000);
    page.setDefaultNavigationTimeout(spec.timeout * 1000);
    page.on('console', msg => process.stderr.write(msg.text() + '\n'));
    let rejectPage;
    const pageFailure = new Promise((_, reject) => {rejectPage = reject;});
    page.on('pageerror', error => {process.stderr.write(String(error) + '\n'); rejectPage(error);});
    await page.goto(`http://127.0.0.1:${server.address().port}/`, {timeout: spec.timeout * 1000});
    await Promise.race([page.waitForFunction(() => window.ready === true, null, {timeout: spec.timeout * 1000}), pageFailure]);
    const graphics = await page.evaluate(() => window.graphicsInfo);
    process.stdout.write(JSON.stringify({ready: true, graphics}) + '\n');
    for await (const line of readline.createInterface({input: process.stdin})) {
        const view = JSON.parse(line);
        await page.evaluate(v => window.renderFrame(v), view);
        const png = await page.screenshot({type: 'png', timeout: spec.timeout * 1000});
        process.stdout.write(JSON.stringify({png: png.toString('base64')}) + '\n');
    }
} finally {
    if (browser) await browser.close();
    server.close();
}

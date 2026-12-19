// Open one headless page in the image's Chrome through the pinned Playwright,
// the way the task 3-063 meeting coordinator does. Prints a JSON receipt.
const path = require('path');
const {chromium} = require(path.join(__dirname, 'node_modules/playwright'));

(async () => {
  const browser = await chromium.launch({
    executablePath: '/usr/bin/google-chrome',
    headless: true,
    args: ['--no-sandbox', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'],
  });
  try {
    const page = await browser.newPage();
    await page.goto('data:text/html,<title>meeting-runtime</title><p id=x>ok</p>');
    const text = await page.textContent('#x');
    if (text !== 'ok') throw Error('unexpected page content');
    process.stdout.write(JSON.stringify({browser: browser.version(), page: text}) + '\n');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });

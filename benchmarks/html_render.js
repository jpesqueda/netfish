// Load + first render time of the interactive topology HTML in headless Chromium.
// Usage: node benchmarks/html_render.js file1.html [file2.html ...]
// Needs Playwright (require('playwright')) and a Chromium build.
const {chromium} = require('playwright');
const path = require('path');
(async () => {
  const browser = await chromium.launch();
  for (const f of process.argv.slice(2)) {
    const page = await browser.newPage({viewport: {width: 1600, height: 1000}});
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
    const t0 = Date.now();
    await page.goto('file://' + path.resolve(f));
    await page.waitForFunction(() => document.querySelectorAll('#canvas *').length > 0);
    const ms = Date.now() - t0;
    const elements = await page.evaluate(() => document.querySelectorAll('#canvas *').length);
    console.log(JSON.stringify({file: f, load_render_ms: ms, svg_elements: elements,
                                errors: errors.length}));
    await page.close();
  }
  await browser.close();
})();

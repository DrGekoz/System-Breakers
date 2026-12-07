// Probe what a subreddit WITHOUT a custom community icon actually renders, so the
// card header can use the same default Reddit uses instead of a made-up placeholder.
//   node tools/probe_default_icon.js shortscarystories
const puppeteer = require('C:/Users/josep/node_modules/puppeteer');

(async () => {
  const subs = process.argv.slice(2);
  const browser = await puppeteer.launch({
    headless: false,
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    userDataDir: 'C:/Users/josep/AppData/Local/Temp/drs-icon-profile',
    args: ['--no-first-run', '--no-default-browser-check',
           '--disable-blink-features=AutomationControlled', '--window-size=1000,760'],
  });
  const page = await browser.newPage();
  await page.setUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ' +
                          '(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36');
  const out = {};
  for (const s of subs) {
    await page.goto(`https://www.reddit.com/r/${s}/`, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await new Promise(r => setTimeout(r, 6000));
    out[s] = await page.evaluate(() => {
      const res = { headerHtml: null, allSrcs: [] };
      const hdr = document.querySelector('shreddit-subreddit-header') ||
                  document.querySelector('[id*="subreddit-header"]') ||
                  document.querySelector('header');
      if (hdr) res.headerHtml = hdr.outerHTML.slice(0, 1200);
      res.allSrcs = [...new Set([...document.querySelectorAll('img')]
        .map(i => i.src).filter(Boolean))].filter(x => /snoo|default|avatar|icon/i.test(x)).slice(0, 10);
      return res;
    });
  }
  console.log(JSON.stringify(out, null, 1));
  await browser.close();
})();

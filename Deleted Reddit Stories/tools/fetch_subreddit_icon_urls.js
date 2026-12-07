// Read the CURRENT community icon URL for subreddits whose archived metadata is missing
// or stale. One-off asset recovery, not a production scraper path: everything the
// pipeline renders from is the cached PNG in cache/reddit_subreddit_icons/.
//
//   node tools/fetch_subreddit_icon_urls.js creepcast shortscarystories ...
const puppeteer = require('C:/Users/josep/node_modules/puppeteer');

(async () => {
  const subs = process.argv.slice(2);
  if (!subs.length) { console.error('usage: node fetch_subreddit_icon_urls.js <sub> [...]'); process.exit(2); }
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
    try {
      await page.goto(`https://www.reddit.com/r/${s}/`, { waitUntil: 'domcontentloaded', timeout: 60000 });
      await new Promise(r => setTimeout(r, 6000));
      out[s] = await page.evaluate(() => {
        const imgs = [...document.querySelectorAll('img')].map(i => i.src || '').filter(Boolean);
        const icons = [...new Set(imgs.filter(x => x.includes('communityIcon') ||
                                                  x.includes('styles.redditmedia.com')))];
        const link = document.querySelector('link[rel="icon"]');
        const og = document.querySelector('meta[property="og:image"]');
        return { title: document.title, icons: icons.slice(0, 6),
                 favicon: link ? link.href : null, og: og ? og.content : null };
      });
    } catch (e) {
      out[s] = { error: String(e).slice(0, 140) };
    }
  }
  console.log(JSON.stringify(out, null, 1));
  await browser.close();
})();

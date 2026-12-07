const path = require('path');
const fs = require('fs');
const { bundle } = require('@remotion/bundler');
const { selectComposition, renderMedia } = require('@remotion/renderer');

async function renderOne(serveUrl, job) {
  const props = job.props;
  const composition = await selectComposition({
    serveUrl,
    id: 'RedditTitleCard',
    inputProps: props,
  });
  await renderMedia({
    composition,
    serveUrl,
    codec: 'h265',
    outputLocation: job.output,
    inputProps: props,
    publicDir: job.publicDir,
    concurrency: job.concurrency || 2,
  });
  process.stdout.write(`[BATCH RENDERED] ${job.output}\n`);
}

async function main() {
  const batchPath = process.argv[2];
  if (!batchPath) throw new Error('usage: node render_title_batch.js batch.json');
  const jobs = JSON.parse(fs.readFileSync(batchPath, 'utf8'));
  if (!Array.isArray(jobs) || jobs.length === 0) return;
  const root = __dirname;
  let serveUrl = await bundle({
    entryPoint: path.join(root, 'src', 'title_entry.tsx'),
    webpackOverride: (config) => config,
  });
  for (const job of jobs) {
    let ok = false;
    // A stale or disk-starved webpack bundle can fail selectComposition /
    // renderMedia mid-batch (delayRender "Waiting for root component to load"
    // or ENOENT on the bundle dir). Retry the card in a FRESH bundle so one
    // bad bundle never kills the remaining cards.
    for (let attempt = 0; attempt < 3 && !ok; attempt++) {
      try {
        if (attempt > 0) {
          try { await serveUrl.close?.(); } catch (_) {}
          serveUrl = await bundle({
            entryPoint: path.join(root, 'src', 'index.tsx'),
            webpackOverride: (config) => config,
          });
        }
        await renderOne(serveUrl, job);
        ok = true;
      } catch (err) {
        process.stdout.write(`[BATCH RETRY ${attempt + 1}] ${job.output}: ${err && err.message ? err.message : err}\n`);
      }
    }
    if (!ok) process.stdout.write(`[BATCH FAILED] ${job.output}\n`);
  }
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exitCode = 1;
});

# Split Node Horror Stories - live queue site

Static site (index.html) + one Netlify Function (submit-story).

## Layout
- index.html          - the whole SPA (queue / find my story / submit)
- functions/submit-story.js - receives web submissions, writes to the
  DrGekoz/drs-story-queue GitHub repo via API token
- functions/queue.js      - server-side queue.json proxy for the private repo
- web-export/           - generated queue.json (do not edit by hand)

## How the live update works (no redeploy ever)
1. PC runs `python queue_web_export.py` -> writes web-export/queue.json
2. `python tools/queue_repo_sync.py push` commits+pushes queue.json to the
   private DrGekoz/drs-story-queue repo
3. The site fetches queue data through the Netlify `queue` function, which
   reads the repo server-side with GITHUB_TOKEN - the browser never needs
   repo access
4. Submissions arrive at `submit-story`, which appends to submissions.json
   in the same repo; the PC's ingest worker pulls them, verifies against
   Arctic Shift, and repacks under all queue rules

## Env vars (Netlify site settings)
- GITHUB_TOKEN  - classic PAT (or fine-grained repo token) with repo scope,
  DrGekoz account. Used ONLY server-side inside Netlify Functions.
- NETLIFY_SITE_URL is provided by Netlify automatically.

## Local dev
- `netlify dev` serves index.html and functions locally.

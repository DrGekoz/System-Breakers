// Netlify Function: submit-story
// Receives {links: [reddit urls], username: "u/name"} from the site,
// validates them, and appends to submissions.json in the
// DrGekoz/drs-story-queue repo via the GitHub REST API.
// The local queue worker (tools/ingest_web_submissions.py) pulls
// pending submissions, verifies them against Arctic Shift, and feeds
// them through queue_admin.py repack --source under all queue rules.
//
// Uses the plain GitHub REST API via global fetch - no npm
// dependency (the bundled octokit is ESM-only and breaks the
// CommonJS Netlify function runtime).
const REPO_OWNER = "DrGekoz";
const REPO_NAME = "drs-story-queue";
const BRANCH = "main";
const SUBMISSIONS_PATH = "submissions.json";

const GH_TOKEN = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
const API = "https://api.github.com";
// Arctic Shift archive (same source the local ingest worker
// verifies against, so the auto-detected username always
// matches what the pipeline sees).
const AS_API = "https://arctic-shift.photon-reddit.com/api";

const REDDIT_URL_RE = /^https?:\/\/(www\.|old\.|new\.|amp\.)?(reddit\.com|redd\.it)\//i;

function jsonHeaders(extra = {}) {
  return {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    ...extra,
  };
}

async function gh(method, path, body, accept = "application/vnd.github+json") {
  const r = await fetch(API + path, {
    method,
    headers: {
      Authorization: `Bearer ${GH_TOKEN}`,
      Accept: accept,
      "User-Agent": "drs-story-queue-netlify",
      "X-GitHub-Api-Version": "2022-11-28",
      "Content-Type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await r.text();
  let json = null;
  try { json = text ? JSON.parse(text) : null; } catch { /* no body */ }
  return { ok: r.ok, status: r.status, json, text };
}

// Fetch a Reddit post's author from Arctic Shift.
// Returns the author username (string) or null when the
// archive does not have the post yet or the author is
// deleted/auto.
async function redditAuthor(postId) {
  const id = String(postId || "").toLowerCase();
  if (!id) return null;
  try {
    const r = await fetch(`${AS_API}/posts/ids?ids=${id}`, {
      headers: { "User-Agent": "drs-story-queue-netlify" },
    });
    if (!r.ok) return null;
    const d = await r.json();
    const data = d && d.data ? d.data : d;
    const list = Array.isArray(data) ? data : [];
    const post = list[0];
    const author = post && post.author ? String(post.author) : "";
    if (!author || author === "[deleted]" || author === "AutoModerator") return null;
    return author;
  } catch (exc) {
    console.error(`redditAuthor(${id}) failed: ${exc}`);
    return null;
  }
}

function extractPostIds(urls) {
  // Returns [{url, id}] where id is the Reddit post id (base36),
  // or null when the URL is not a comments/redd.it link.
  return urls.map((raw) => {
    const u = String(raw || "").trim();
    if (!REDDIT_URL_RE.test(u)) return { url: u, id: null };
    // redd.it/ID short links
    let m = u.match(/redd\.it\/([A-Za-z0-9]+)/i);
    if (m) return { url: u, id: m[1].toLowerCase() };
    // reddit.com/comments/ID/...  and  reddit.com/r/<sub>/comments/ID/...
    m = u.match(/reddit\.com\/(?:r\/[^/?#]+\/)?comments\/([A-Za-z0-9]+)/i);
    if (m) return { url: u, id: m[1].toLowerCase() };
    return { url: u, id: null };
  });
}

async function readSubmissions() {
  const r = await gh("GET", `/repos/${REPO_OWNER}/${REPO_NAME}/contents/${SUBMISSIONS_PATH}?ref=${BRANCH}`);
  if (r.status === 404) return { subs: [], sha: null };
  if (!r.ok) throw new Error(`read submissions ${r.status}: ${r.text.slice(0, 200)}`);
  const content = Buffer.from(r.json.content, "base64").toString("utf-8");
  const parsed = JSON.parse(content);
  return { subs: Array.isArray(parsed.submissions) ? parsed.submissions : [], sha: r.json.sha };
}

exports.handler = async (event) => {
  if (event.httpMethod === "OPTIONS") return { statusCode: 204, headers: jsonHeaders(), body: "" };
  if (event.httpMethod !== "POST") {
    return { statusCode: 405, headers: jsonHeaders(), body: JSON.stringify({ error: "POST only" }) };
  }

  let payload;
  try {
    payload = JSON.parse(event.body || "{}");
  } catch {
    return { statusCode: 400, headers: jsonHeaders(), body: JSON.stringify({ error: "invalid JSON body" }) };
  }

  const links = Array.isArray(payload.links) ? payload.links : [];
  const username = String(payload.username || "").trim();

  if (!links.length || links.length > 50) {
    return { statusCode: 400, headers: jsonHeaders(), body: JSON.stringify({ error: "Send 1-50 story links." }) };
  }

  const parsed = extractPostIds(links);
  const bad = parsed.filter((p) => !p.id);
  if (bad.length) {
    return {
      statusCode: 400,
      headers: jsonHeaders(),
      body: JSON.stringify({
        error: "One or more links are not Reddit post links.",
        detail: bad.slice(0, 3).map((p) => p.url).join(" , "),
      }),
    };
  }
  if (new Set(parsed.map((p) => p.id)).size !== parsed.length) {
    return { statusCode: 400, headers: jsonHeaders(), body: JSON.stringify({ error: "Duplicate links in the same submission." }) };
  }

  // ---- AUTO-DETECT the submitter's Reddit username from the
  // linked post's author (Arctic Shift). A typed username is
  // only a fallback for the rare case the archive has not
  // indexed the post yet. For multi-part stories every part
  // must be by the same author, so the parts are proven to
  // belong to one person before they are queued.
  const authors = [];
  for (const p of parsed) {
    const a = await redditAuthor(p.id);
    if (a) authors.push(a);
  }
  let detected = authors.length ? authors[0] : null;
  if (detected && authors.some((a) => a.toLowerCase() !== detected.toLowerCase())) {
    return {
      statusCode: 400,
      headers: jsonHeaders(),
      body: JSON.stringify({
        error: "Parts of a multi-part story must be posted by the same Reddit user.",
        detail: `Found authors: ${[...new Set(authors.map((a) => "u/" + a))].join(", ")}`,
      }),
    };
  }
  const finalUsername = detected || username;
  if (!finalUsername || !/^[A-Za-z0-9_-]{3,21}$/.test(finalUsername)) {
    return {
      statusCode: 400,
      headers: jsonHeaders(),
      body: JSON.stringify({
        error: "Could not read the post author. If the story was just posted, wait a few minutes for Reddit to index it, or type your Reddit username.",
      }),
    };
  }

  if (!GH_TOKEN) {
    console.error("GITHUB_TOKEN missing");
    return { statusCode: 500, headers: jsonHeaders(), body: JSON.stringify({ error: "Submission store not configured." }) };
  }

  // Rate limit + duplicate guard, per repo state.
  let store;
  try {
    store = await readSubmissions();
  } catch (e) {
    console.error("read failed", e);
    return { statusCode: 502, headers: jsonHeaders(), body: JSON.stringify({ error: "Could not read the submission store. Try again shortly." }) };
  }
  const subs = store.subs;

  const perUser = subs.filter(
    (s) => s.status === "pending" && String(s.username || "").toLowerCase() === finalUsername.toLowerCase()
  ).length;
  if (perUser >= 5) {
    return { statusCode: 429, headers: jsonHeaders(), body: JSON.stringify({ error: "You already have 5 submissions pending review. Wait for one to be processed." }) };
  }

  const known = new Set();
  subs.forEach((s) => (s.links || []).forEach((l) => known.add(String(l.id || l.url || "").toLowerCase())));
  const dupes = parsed.filter((p) => known.has(p.id));
  if (dupes.length) {
    return { statusCode: 409, headers: jsonHeaders(), body: JSON.stringify({ error: "That story is already in the queue or pending review.", already_queued: true }) };
  }

  const record = {
    submission_id: "sub_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
    submitted_at: new Date().toISOString(),
    username: finalUsername,
    multi_part: parsed.length > 1,
    links: parsed.map((p, i) => ({ url: p.url, id: p.id, part: i + 1 })),
    status: "pending", // pending -> queued (with episode) | rejected (reason)
    reason: null,
    episode_number: null,
  };

  const list = [...subs, record];
  const content = Buffer.from(
    JSON.stringify({ submissions: list }, null, 2),
    "utf-8"
  ).toString("base64");

  try {
    await gh("PUT", `/repos/${REPO_OWNER}/${REPO_NAME}/contents/${SUBMISSIONS_PATH}`, {
      message: `web submission ${record.submission_id} (u/${finalUsername}, ${parsed.length} part(s))`,
      content,
      branch: BRANCH,
      sha: store.sha || undefined,
    });
  } catch (e) {
    console.error("github write failed", e);
    return { statusCode: 500, headers: jsonHeaders(), body: JSON.stringify({ error: "Could not store the submission. Try again shortly." }) };
  }

  return {
    statusCode: 200,
    headers: jsonHeaders(),
    body: JSON.stringify({
      message: `Received your ${parsed.length > 1 ? parsed.length + "-part story" : "story"}. It enters the live queue after verification.`,
      submission_id: record.submission_id,
      multi_part: record.multi_part,
      parts: parsed.length,
    }),
  };
};

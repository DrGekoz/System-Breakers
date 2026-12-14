// Netlify Function: queue
// Server-side proxy that reads queue.json from the PRIVATE
// DrGekoz/drs-story-queue repo and returns it to the browser.
// The browser therefore never needs repo access, and the queue
// data stays private while the site stays live without redeploy.
//
// Uses the plain GitHub REST API via global fetch - no npm
// dependency (the bundled octokit is ESM-only and breaks the
// CommonJS Netlify function runtime).
const REPO_OWNER = "DrGekoz";
const REPO_NAME = "drs-story-queue";
const BRANCH = "main";
const QUEUE_PATH = "queue.json";

const GH_TOKEN = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
const API = "https://api.github.com";

function jsonHeaders(extra = {}) {
  return {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Cache-Control": "public, max-age=30, stale-while-revalidate=300",
    ...extra,
  };
}

async function ghGet(path, accept = "application/vnd.github+json") {
  const r = await fetch(API + path, {
    headers: {
      Authorization: `Bearer ${GH_TOKEN}`,
      Accept: accept,
      "User-Agent": "drs-story-queue-netlify",
      "X-GitHub-Api-Version": "2022-11-28",
    },
  });
  if (!r.ok) {
    const err = new Error(`github api ${r.status} for ${path}`);
    err.status = r.status;
    throw err;
  }
  return r;
}

exports.handler = async (event) => {
  if (event.httpMethod === "OPTIONS") {
    return { statusCode: 204, headers: jsonHeaders(), body: "" };
  }
  if (event.httpMethod !== "GET") {
    return { statusCode: 405, headers: jsonHeaders(), body: JSON.stringify({ error: "GET only" }) };
  }
  if (!GH_TOKEN) {
    console.error("GITHUB_TOKEN missing on queue function");
    return { statusCode: 500, headers: jsonHeaders(), body: JSON.stringify({ error: "queue source not configured" }) };
  }
  try {
    const r = await ghGet(
      `/repos/${REPO_OWNER}/${REPO_NAME}/contents/${QUEUE_PATH}?ref=${BRANCH}`
    );
    const data = await r.json();
    const body = Buffer.from(data.content, "base64").toString("utf-8");
    // The repo's latest commit on main = the most recent
    // push from the PC = "last synced with GitHub".
    let repo = { sha: null, synced_at: null, short: null };
    try {
      const c = await ghGet(
        `/repos/${REPO_OWNER}/${REPO_NAME}/commits/${BRANCH}`
      );
      const commit = await c.json();
      repo.sha = commit.sha || null;
      repo.short = repo.sha ? repo.sha.slice(0, 7) : null;
      repo.synced_at =
        (commit.commit &&
          commit.commit.committer &&
          commit.commit.committer.date) ||
        (commit.commit && commit.commit.author && commit.commit.author.date) ||
        null;
    } catch (ce) {
      console.error("commit fetch failed (non-fatal)", ce.message);
    }
    return {
      statusCode: 200,
      headers: jsonHeaders({ "X-Queue-File-SHA": data.sha }),
      body: JSON.stringify(
        Object.assign(
          {},
          JSON.parse(body),
          { synced_at: repo.synced_at, repo: repo }
        )
      ),
    };
  } catch (e) {
    console.error("queue fetch failed", e);
    return { statusCode: 502, headers: jsonHeaders(), body: JSON.stringify({ error: "could not load queue" }) };
  }
};

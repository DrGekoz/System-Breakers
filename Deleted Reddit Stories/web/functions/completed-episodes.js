// Netlify Function: completed-episodes
// Server-side proxy that reads completed_episodes.json
// (the published-episode LEDGER: episode data, story
// links, authors list, YouTube URL/id) from the PRIVATE
// DrGekoz/drs-story-queue repo and returns it to the
// browser. The browser never needs repo access, and the
// completed list updates live whenever the PC pushes a
// new ledger - no redeploy.
//
// Mirrors queue.js: plain GitHub REST via global fetch
// (the bundled octokit is ESM-only and breaks the
// CommonJS Netlify function runtime).
const REPO_OWNER = "DrGekoz";
const REPO_NAME = "drs-story-queue";
const BRANCH = "main";
const LEDGER_PATH = "completed_episodes.json";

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
    console.error("GITHUB_TOKEN missing on completed-episodes function");
    return { statusCode: 500, headers: jsonHeaders(), body: JSON.stringify({ error: "ledger source not configured" }) };
  }
  try {
    const r = await ghGet(
      `/repos/${REPO_OWNER}/${REPO_NAME}/contents/${LEDGER_PATH}?ref=${BRANCH}`
    );
    const data = await r.json();
    const body = Buffer.from(data.content, "base64").toString("utf-8");
    return {
      statusCode: 200,
      headers: jsonHeaders({ "X-Ledger-File-SHA": data.sha }),
      body,
    };
  } catch (e) {
    console.error("completed-episodes fetch failed", e);
    return { statusCode: 502, headers: jsonHeaders(), body: JSON.stringify({ error: "could not load completed episodes" }) };
  }
};

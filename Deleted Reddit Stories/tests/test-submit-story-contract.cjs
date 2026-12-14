"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const webRoot = path.join(__dirname, "..", "web");
const html = fs.readFileSync(path.join(webRoot, "index.html"), "utf8");
const functionSource = fs.readFileSync(path.join(webRoot, "functions", "submit-story.js"), "utf8");

// Lock the browser-to-function field contract in place.
assert.match(html, /JSON\.stringify\(\{\s*links:\s*urls,\s*username:\s*username\s*\|\|\s*undefined\s*\}\)/);
assert.match(functionSource, /Array\.isArray\(payload\.links\)/);

// Exercise the real Netlify handler with mocked Reddit/GitHub APIs. No network
// request or external write is made by this test.
(async () => {
  const oldToken = process.env.GITHUB_TOKEN;
  const oldFetch = global.fetch;
  process.env.GITHUB_TOKEN = "contract-test-token";

  let writtenSubmission = null;
  const submissionsJson = JSON.stringify({ submissions: [] });
  const okResponse = (body, status = 200) => ({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  });

  global.fetch = async (url, init = {}) => {
    const target = String(url);
    if (target.startsWith("https://arctic-shift.photon-reddit.com/api/posts/ids?ids=abc123")) {
      return okResponse({ data: [{ id: "abc123", author: "tester_1" }] });
    }
    if (target.includes("/repos/DrGekoz/drs-story-queue/contents/submissions.json")) {
      if (init.method === "GET") {
        return okResponse({
          content: Buffer.from(submissionsJson, "utf8").toString("base64"),
          sha: "test-sha",
        });
      }
      if (init.method === "PUT") {
        writtenSubmission = JSON.parse(init.body);
        return okResponse({ content: {} });
      }
    }
    throw new Error(`Unexpected mocked request: ${init.method || "GET"} ${target}`);
  };

  try {
    const { handler } = require(path.join(webRoot, "functions", "submit-story.js"));
    const response = await handler({
      httpMethod: "POST",
      body: JSON.stringify({
        links: ["https://www.reddit.com/r/test/comments/abc123/test-story/"],
      }),
    });

    assert.equal(response.statusCode, 200);
    assert.ok(writtenSubmission, "handler should write to the GitHub submissions store");
    const stored = JSON.parse(Buffer.from(writtenSubmission.content, "base64").toString("utf8"));
    assert.equal(stored.submissions.length, 1);
    assert.equal(stored.submissions[0].status, "pending");
    assert.equal(stored.submissions[0].username, "tester_1");
    assert.equal(stored.submissions[0].links[0].id, "abc123");
    process.stdout.write("PASS: form contract matches, Netlify handler auto-detects author when username is omitted, and creates a pending submission (mocked APIs)\n");
  } finally {
    global.fetch = oldFetch;
    if (oldToken === undefined) delete process.env.GITHUB_TOKEN;
    else process.env.GITHUB_TOKEN = oldToken;
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

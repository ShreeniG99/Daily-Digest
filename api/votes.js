// Vercel serverless function — the owner's up/down votes.
//
// Votes live in config/votes.json as {id: {v: 1|-1, ts}}. The daily build shows the
// latest ones to the editor (scripts/editor.py) as examples of the reader's taste.
//
//   GET  /api/votes                      -> { votes }
//   POST /api/votes {votes: {id: 1|0|-1}} -> { votes }   (0 removes; needs x-dd-key)
//
// Same env as api/channels.js. Unlike channels, writing without DD_WRITE_KEY set is
// refused: votes steer the ranking.

const REPO = process.env.GH_REPO;
const BRANCH = process.env.GH_BRANCH || "main";
const TOKEN = process.env.GH_TOKEN;
const WRITE_KEY = process.env.DD_WRITE_KEY;
const URL_ = `https://api.github.com/repos/${REPO}/contents/config/votes.json`;
const HEADERS = {
  Authorization: `Bearer ${TOKEN}`,
  Accept: "application/vnd.github+json",
  "User-Agent": "daily-digest",
};
const KEEP = 500; // newest votes kept in the file

async function load() {
  const r = await fetch(`${URL_}?ref=${BRANCH}`, { headers: HEADERS });
  if (r.status === 404) return { votes: {} };
  if (!r.ok) throw new Error(`GitHub read ${r.status}`);
  const j = await r.json();
  return { sha: j.sha, votes: JSON.parse(Buffer.from(j.content, "base64").toString("utf8")).votes || {} };
}

// Returns false when someone else wrote the file first (409), so the caller retries.
async function save(votes, sha) {
  const newest = Object.entries(votes).sort((a, b) => b[1].ts - a[1].ts).slice(0, KEEP);
  const text = JSON.stringify({ votes: Object.fromEntries(newest) }, null, 1) + "\n";
  const r = await fetch(URL_, {
    method: "PUT",
    headers: HEADERS,
    body: JSON.stringify({
      message: "app: votes", sha, branch: BRANCH,
      content: Buffer.from(text, "utf8").toString("base64"),
    }),
  });
  if (r.status === 409) return false;
  if (!r.ok) throw new Error(`GitHub write ${r.status}`);
  return true;
}

module.exports = async (req, res) => {
  const send = (status, body) => {
    res.statusCode = status;
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify(body));
  };
  if (!REPO || !TOKEN) return send(500, { error: "server not configured (GH_REPO / GH_TOKEN)" });
  try {
    if (req.method === "GET") return send(200, { votes: (await load()).votes });
    if (req.method !== "POST") return send(405, { error: "method not allowed" });
    if (!WRITE_KEY || req.headers["x-dd-key"] !== WRITE_KEY) return send(401, { error: "unauthorized" });

    const body = typeof req.body === "string" ? JSON.parse(req.body) : req.body;
    const changes = Object.entries((body && body.votes) || {})
      .filter(([id, v]) => /^[0-9a-f]{16}$/.test(id) && [1, 0, -1].includes(v));
    if (!changes.length || changes.length > KEEP) return send(400, { error: "no valid votes" });

    for (let attempt = 0; attempt < 3; attempt++) {
      const { sha, votes } = await load();
      for (const [id, v] of changes) {
        if (v) votes[id] = { v, ts: Math.floor(Date.now() / 1000) };
        else delete votes[id];
      }
      if (await save(votes, sha)) return send(200, { votes });
    }
    return send(409, { error: "busy, try again" });
  } catch (e) {
    return send(500, { error: String((e && e.message) || e) });
  }
};

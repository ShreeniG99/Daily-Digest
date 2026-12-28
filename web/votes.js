/* Up/down votes. Saved on this device first, then synced to the repo through
   /api/votes, where the next build learns from them. Votes that haven't synced stay
   queued, so nothing is lost when offline or before a sync key is set. */
(function () {
  const VOTES = 'dd-votes-v1';      // {id: 1|-1}
  const QUEUE = 'dd-votes-queue';   // {id: 1|0|-1} not synced yet
  const KEY = 'dd-sync-key';        // shared with channels.jsx
  const read = (k) => { try { return JSON.parse(localStorage.getItem(k)) || {}; } catch (e) { return {}; } };
  const write = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };

  let timer, onChange = () => {};
  let error = '';                   // why the last sync failed, in the reader's words

  // Server votes, with this device's unsynced ones on top.
  function adopt(remote) {
    const votes = {};
    for (const id in remote) votes[id] = remote[id].v;
    const queue = read(QUEUE);
    for (const id in queue) { if (queue[id]) votes[id] = queue[id]; else delete votes[id]; }
    write(VOTES, votes);
  }

  async function sync() {
    clearTimeout(timer);
    const sent = read(QUEUE);
    if (!Object.keys(sent).length) return;
    const key = localStorage.getItem(KEY);
    if (!key) { error = 'nokey'; return onChange(); }
    try {
      const r = await fetch('api/votes', {
        method: 'POST', keepalive: true, body: JSON.stringify({ votes: sent }),
        headers: { 'Content-Type': 'application/json', 'x-dd-key': key },
      });
      if (r.status === 401) { localStorage.removeItem(KEY); error = 'badkey'; return onChange(); }
      if (!r.ok) throw new Error(r.status);
      const { votes } = await r.json();
      const queue = read(QUEUE);    // keep anything changed while this was in flight
      for (const id in sent) if (queue[id] === sent[id]) delete queue[id];
      write(QUEUE, queue);
      adopt(votes);
      error = '';
    } catch (e) { error = 'failed'; }
    onChange();
  }

  window.DDVotes = {
    of: (id) => read(VOTES)[id] || 0,
    // Tapping the same arrow again takes the vote back.
    toggle(id, v) {
      const votes = read(VOTES), queue = read(QUEUE);
      const next = votes[id] === v ? 0 : v;
      if (next) votes[id] = next; else delete votes[id];
      queue[id] = next;
      write(VOTES, votes); write(QUEUE, queue);
      clearTimeout(timer);
      timer = setTimeout(sync, 5000);   // one commit per burst of votes, not per tap
    },
    unsynced: () => (error ? Object.keys(read(QUEUE)).length : 0),
    reason: () => error,
    connect() {
      const k = localStorage.getItem(KEY)
        || window.prompt('Enter your sync key (the DD_WRITE_KEY you set in Vercel):');
      if (k && k.trim()) { localStorage.setItem(KEY, k.trim()); sync(); }
    },
    start(fn) {
      onChange = fn;
      fetch('api/votes', { cache: 'no-store' })
        .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
        .then((d) => { adopt(d.votes); fn(); })
        .catch(() => {})
        .then(sync);
      document.addEventListener('visibilitychange', () => { if (document.hidden) sync(); });
    },
  };
})();

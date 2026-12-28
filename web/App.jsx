const { useState, useMemo, useEffect } = React;
let DS, Icon, Badge, Tag, ItemCard, EmptyState, Button, IconButton, ScoreSignal, ThemeToggle;

const KINDS = [
  { value: 'all', label: 'All' },
  { value: 'news', label: 'News', icon: 'newspaper' },
  { value: 'youtube', label: 'Videos', icon: 'youtube' },
  { value: 'paper', label: 'Papers', icon: 'file-text' },
  { value: 'repo', label: 'Repos', icon: 'github' },
  { value: 'opportunity', label: 'Opportunities', icon: 'briefcase' },
];

function useTheme() {
  const [night, setNight] = useState(() => localStorage.getItem('dd-theme') === 'night');
  useEffect(() => {
    document.documentElement.dataset.theme = night ? 'night' : '';
    localStorage.setItem('dd-theme', night ? 'night' : 'day');
  }, [night]);
  return [night, setNight];
}

const STALE_AFTER = 36 * 3600;   // seconds; the build runs daily

// Overlay each item's read/saved status and vote from the client-side stores.
function withStatus(list) {
  return (list || []).map((i) => ({ ...i, status: window.DDStore.statusOf(i), vote: window.DDVotes.of(i.id) }));
}

function App() {
  const [data, setData] = useState(undefined);   // undefined=loading; {items,todo} or {error}
  const [past, setPast] = useState(null);         // {date, ...payload} when browsing an earlier day
  const [week, setWeek] = useState(null);         // lazy-loaded highlights
  const [tick, setTick] = useState(0);            // bump to re-read DDStore
  const bump = () => setTick((t) => t + 1);

  const [kind, setKind] = useState('all');
  const [view, setView] = useState('all');        // all | unread | saved | week
  const [night, setNight] = useTheme();
  const [query, setQuery] = useState('');
  const [reading, setReading] = useState(null);
  const [channelsOpen, setChannelsOpen] = useState(false);

  useEffect(() => {
    try { window.DDStore.purge(); } catch (e) { /* never block the first render */ }
    Promise.resolve(window.DD_READY)
      .then((d) => setData(d || { error: 'no data', items: [], todo: '' }))
      .catch((e) => setData({ error: String(e), items: [], todo: '' }));
  }, []);
  useEffect(() => { window.DDVotes.start(bump); }, []);
  useEffect(() => {
    if (view === 'week' && week === null) window.DD_LOAD_WEEK().then((items) => setWeek(items));
  }, [view, week]);

  const [navOpen, setNavOpen] = useState(() => {
    const s = localStorage.getItem('dd-nav');
    if (s === 'open') return true;
    if (s === 'closed') return false;
    return window.innerWidth >= 920;
  });
  useEffect(() => { localStorage.setItem('dd-nav', navOpen ? 'open' : 'closed'); }, [navOpen]);

  useEffect(() => {
    document.body.style.overflow = reading ? 'hidden' : '';
    return () => { document.body.style.overflow = ''; };
  }, [reading]);

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape' && !reading && window.innerWidth < 920) setNavOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [reading]);

  // publish.py already picks what is current, so everything in items.json is today's.
  const feed = useMemo(() => withStatus(((past || data) && (past || data).items) || []), [data, past, tick]);
  const savedList = useMemo(() => withStatus(window.DDStore.savedItems()), [tick]);
  const weekList = useMemo(() => withStatus(week || []), [week, tick]);

  const counts = useMemo(() => {
    const c = { all: feed.length, unread: 0, saved: savedList.length };
    feed.forEach((i) => { if (i.status !== 'read') c.unread++; });
    return c;
  }, [feed, savedList]);

  const base = view === 'saved' ? savedList : view === 'week' ? weekList : feed;
  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return base.filter((i) => {
      if (kind !== 'all' && i.kind !== kind) return false;
      if (view === 'unread' && i.status === 'read') return false;
      if (q) {
        const hay = `${i.title} ${i.source} ${i.author} ${(i.tags || []).join(' ')}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [base, kind, view, query]);

  const onRead = (item) => {
    if (window.DDStore.isRead(item.id)) window.DDStore.markUnread(item.id);
    else window.DDStore.markRead(item.id);
    bump();
  };
  const onSave = (item) => {
    if (window.DDStore.isSaved(item.id)) window.DDStore.unsave(item.id);
    else window.DDStore.save(item);
    bump();
  };
  const onOpenSource = (item) => { if (item.url && item.url !== '#') window.open(item.url, '_blank', 'noopener'); };

  const openReading = (item) => {
    if (!window.DDStore.isRead(item.id) && !window.DDStore.isSaved(item.id)) window.DDStore.markRead(item.id);
    setReading(item);
    bump();
  };
  const readingLive = reading ? withStatus([reading])[0] : null;
  const onVote = (item, v) => { window.DDVotes.toggle(item.id, v); bump(); };

  const navTo = (fn) => { fn(); if (window.innerWidth < 920) setNavOpen(false); };

  if (data === undefined) return <LoadingScreen />;
  if (data.error) return <ErrorScreen night={night} setNight={setNight} />;

  // days[0] is today; the arrows step through the kept ones.
  const days = data.days || [];
  const at = past ? days.indexOf(past.date) : 0;
  const goTo = (i) => {
    if (i <= 0) return setPast(null);
    window.DD_LOAD_DAY(days[i]).then((d) => { if (d) setPast({ ...d, date: days[i] }); });
  };
  const shown = past || data;
  const brief = shown.brief || {};
  const todo = shown.todo || '';
  const showBrief = view === 'all' && kind === 'all' && !query.trim() && (brief.text || todo);
  const handlers = { onOpen: openReading, onRead, onSave, onVote };

  return (
    <div className="dd-app dd-paper" data-nav={navOpen ? 'open' : 'closed'}>
      <Header night={night} setNight={setNight}
        navOpen={navOpen} onToggleNav={() => setNavOpen((o) => !o)}
        query={query} setQuery={setQuery} />

      <div className="dd-frame">
        <div className="dd-scrim" onClick={() => setNavOpen(false)} />
        <Sidebar view={view} setView={(v) => navTo(() => { setView(v); setPast(null); })} counts={counts}
          onOpenChannels={() => navTo(() => setChannelsOpen(true))}
          onClose={() => setNavOpen(false)} />

        <main className="dd-main">
          <Notices generated={data.generated_ts} />
          <PageHead view={view} generated={shown.generated_ts} visible={visible.length} past={past}
            older={days[at + 1] && (() => goTo(at + 1))} newer={past && (() => goTo(at - 1))} />
          {showBrief && <Brief brief={brief} todo={todo} stats={shown.stats} items={feed} onOpen={openReading} />}
          <FilterBar kind={kind} setKind={setKind} base={base} />
          {visible.length === 0
            ? <Feed.Empty view={view} />
            : <RankedList items={visible} {...handlers} />}
        </main>
      </div>

      {readingLive && (
        <ReadingView item={readingLive} onClose={() => setReading(null)}
          onSave={onSave} onVote={onVote} onOpenSource={onOpenSource} />
      )}

      {channelsOpen && window.ChannelsModal && (
        <window.ChannelsModal onClose={() => setChannelsOpen(false)} />
      )}
    </div>
  );
}

function LoadingScreen() {
  return (
    <div className="dd-boot">
      <div className="dd-boot__spinner" />
      <p>Loading your digest…</p>
    </div>
  );
}

function ErrorScreen({ night, setNight }) {
  return (
    <div className="dd-app dd-paper">
      <Header night={night} setNight={setNight} navOpen={false} onToggleNav={() => {}}
        query="" setQuery={() => {}} />
      <main className="dd-main">
        <EmptyState variant="error" icon="alert-triangle" title="Couldn’t load items.json">
          The daily digest data isn’t available yet. Once the ingest workflow has run and
          published, your items will appear here.
        </EmptyState>
      </main>
    </div>
  );
}

function Header({ night, setNight, navOpen, onToggleNav, query, setQuery }) {
  const Line = window.DDLineIcon;
  return (
    <header className="dd-head">
      <button className="dd-navtoggle" onClick={onToggleNav}
        aria-pressed={navOpen} aria-label={navOpen ? 'Close navigation' : 'Open navigation'}>
        <Line name={navOpen ? 'panel-left' : 'menu'} size={20} />
      </button>
      <div className="dd-brand">
        <img src="assets/logo-mark.png" alt="" />
        <div>
          <div className="dd-brand__name">Daily Digest</div>
          <div className="dd-brand__sub">Personalized News &amp; Curation</div>
        </div>
      </div>
      <div className="dd-head__spacer" />
      <label className="dd-search">
        <Icon name="search" size={16} />
        <input placeholder={'Search the digest…'} value={query}
          onChange={(e) => setQuery(e.target.value)} />
      </label>
      <ThemeToggle checked={night} onChange={setNight} />
    </header>
  );
}

function Sidebar({ view, setView, counts, onOpenChannels, onClose }) {
  const Line = window.DDLineIcon;
  return (
    <aside className="dd-sidebar">
      <div className="dd-sidebar__inner">
        <div className="dd-sidebar__head">
          <span className="dd-side-group__h" style={{ margin: 0 }}>Browse</span>
          <button className="dd-sidebar__close" onClick={onClose} aria-label="Close navigation">
            <Line name="x" size={18} />
          </button>
        </div>
        <div className="dd-side-group">
          <div className="dd-side-group__h">Library</div>
          <nav className="dd-nav">
            <button className="dd-nav__item" aria-current={view === 'all'} onClick={() => setView('all')}>
              <Icon name="newspaper" size={17} /> Today<span className="dd-nav__count">{counts.all}</span>
            </button>
            <button className="dd-nav__item" aria-current={view === 'unread'} onClick={() => setView('unread')}>
              <Icon name="sparkles" size={17} /> Unread<span className="dd-nav__count">{counts.unread}</span>
            </button>
            <button className="dd-nav__item" aria-current={view === 'week'} onClick={() => setView('week')}>
              <Line name="calendar" size={17} /> Weekly highlights
            </button>
            <button className="dd-nav__item" aria-current={view === 'saved'} onClick={() => setView('saved')}>
              <Icon name="bookmark" size={17} /> Saved<span className="dd-nav__count">{counts.saved}</span>
            </button>
          </nav>
        </div>
        <div className="dd-side-group">
          <div className="dd-side-group__h">Manage</div>
          <nav className="dd-nav">
            <button className="dd-nav__item" onClick={onOpenChannels}>
              <Icon name="youtube" size={17} /> Your channels
            </button>
          </nav>
        </div>
      </div>
    </aside>
  );
}

/* Things the reader should know before trusting the page. */
function Notices({ generated }) {
  const stale = generated && Date.now() / 1000 - generated > STALE_AFTER;
  const n = window.DDVotes.unsynced();
  const why = { nokey: 'they need your sync key', badkey: 'that sync key was not accepted', failed: 'the server could not save them' };
  return (
    <>
      {stale && (
        <p className="dd-notice" role="status">
          This digest was built {window.ddRelTime(generated)}. The latest build did not finish; check the
          repo’s open issues.
        </p>
      )}
      {n > 0 && (
        <p className="dd-notice" role="status">
          {n} vote{n > 1 ? 's are' : ' is'} saved on this device but not synced: {why[window.DDVotes.reason()]}.{' '}
          <button onClick={() => window.DDVotes.connect()}>
            {window.DDVotes.reason() === 'failed' ? 'Try again' : 'Enter key'}
          </button>
        </p>
      )}
    </>
  );
}

function PageHead({ view, generated, visible, past, older, newer }) {
  const date = generated && new Date(generated * 1000)
    .toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' });
  const title = view === 'saved' ? 'Saved'
    : view === 'week' ? 'Weekly highlights'
    : view === 'unread' ? 'Unread'
    : past ? date : 'Today’s digest';
  return (
    <div className="dd-pagehead">
      <h1>{title}</h1>
      <p>{[view !== 'saved' && title !== date && date, `${visible} item${visible === 1 ? '' : 's'}`].filter(Boolean).join(' · ')}</p>
      {view === 'all' && (older || newer) && (
        <nav aria-label="Days">
          {older && <button onClick={older}>← Day before</button>}
          {newer && <button onClick={newer}>Next day →</button>}
        </nav>
      )}
    </div>
  );
}

/* Kind filter. Counts follow the current view (today, week, saved). */
function FilterBar({ kind, setKind, base }) {
  const count = (k) => (k === 'all' ? base.length : base.filter((i) => i.kind === k).length);
  return (
    <div className="dd-filterbar">
      {KINDS.map((k) => (
        <button key={k.value} aria-pressed={kind === k.value} onClick={() => setKind(k.value)}>
          {k.label} {count(k.value)}
        </button>
      ))}
    </div>
  );
}

function Feed() { return null; }
Feed.Empty = function ({ view }) {
  const map = {
    saved: { icon: 'bookmark', title: 'Nothing saved yet', body: 'Tap Save on any story to keep it here for up to a month.' },
    unread: { icon: 'check-circle', title: 'All caught up', body: 'You’ve read everything in this view. Nicely done.' },
    week: { icon: 'inbox', title: 'No weekly highlights yet', body: 'Highlights build up over the week as the digest runs each day.' },
    all: { icon: 'inbox', title: 'No items here', body: 'Try another kind, or run the pipeline to fetch a fresh digest.' },
  };
  const e = map[view] || map.all;
  return <EmptyState variant="empty" icon={e.icon} title={e.title}>{e.body}</EmptyState>;
};

let RankedList, Brief, ReadingView;

function mount() {
  if (window.__ddMounting) return;
  DS = window.DailyDigestDesignSystem_c5ce8c;
  if (!DS || !window.RankedList || !window.ReadingView || !window.ChannelsModal || !window.DDStore) { return setTimeout(mount, 30); }
  window.__ddMounting = true;
  ({ Icon, Badge, Tag, ItemCard, EmptyState, Button, IconButton, ScoreSignal, ThemeToggle } = DS);
  ({ RankedList, Brief, ReadingView } = window);
  // Create the React root once per page — guarded on window so a second
  // evaluation of this script (Babel re-run, navigation quirk) can't call
  // createRoot twice on the same container.
  if (!window.__ddRoot) window.__ddRoot = ReactDOM.createRoot(document.getElementById('root'));
  window.__ddRoot.render(<App />);
}
mount();

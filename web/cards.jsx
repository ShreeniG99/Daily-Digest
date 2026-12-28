/* Daily Digest — card surfaces and shared helpers.
   Loaded as its own Babel script; everything the rest of the app needs
   is exported onto `window` at the bottom of the file. */
const { useState: useCardState } = React;

/* ---- shared helpers ---------------------------------------------------- */
function relTime(ts) {
  if (!ts) return '';
  const s = Math.max(1, Math.floor(Date.now() / 1000 - ts));
  const u = [['y', 31536000], ['mo', 2592000], ['w', 604800], ['d', 86400], ['h', 3600], ['m', 60]];
  for (const [label, secs] of u) {
    const n = Math.floor(s / secs);
    if (n >= 1) return `${n}${label} ago`;
  }
  return 'just now';
}

function readMins(text) {
  const w = (text || '').trim().split(/\s+/).filter(Boolean).length;
  return Math.max(1, Math.round(w / 130) + 2);
}

function initials(name) {
  const parts = (name || '').replace(/[^A-Za-z .]/g, '').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return 'DD';
  return (parts[0][0] + (parts[1] ? parts[1][0] : '')).toUpperCase();
}

const KIND_META = {
  news:        { glyph: 'newspaper', label: 'News',        caption: 'Story image' },
  youtube:     { glyph: 'youtube',   label: 'Video',       caption: 'Video still' },
  paper:       { glyph: 'file-text', label: 'Paper',       caption: 'Figure from paper' },
  repo:        { glyph: 'github',    label: 'Repository',  caption: 'Project preview' },
  opportunity: { glyph: 'briefcase', label: 'Opportunity', caption: 'Role preview' },
};

/* Self-contained chrome icons — independent of the DS bundle. Includes a share
   glyph (a paper-plane) since the DS icon set has none. */
const LINE_PATHS = {
  menu: 'M4 6h16M4 12h16M4 18h16',
  'panel-left': 'M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM9 3v18',
  'arrow-left': 'M19 12H5M12 19l-7-7 7-7',
  x: 'M18 6 6 18M6 6l12 12',
  eye: 'M2.5 12S5.5 5.5 12 5.5 21.5 12 21.5 12 18.5 18.5 12 18.5 2.5 12 2.5 12',
  clock: 'M12 7v5l3 2',
  image: 'M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 16l5-5 4 4M14 13l2-2 5 5',
  share: 'M22 2 11 13M22 2l-7 20-4-9-9-4 20-7z',
  calendar: 'M5 4h14a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zM4 9h16M8 3v4M16 3v4',
};
function LineIcon({ name, size = 20, strokeWidth = 2, style }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
      style={{ display: 'block', flex: 'none', ...style }}>
      {name === 'eye'
        ? (<><path d={LINE_PATHS.eye} /><circle cx="12" cy="12" r="3" /></>)
        : <path d={LINE_PATHS[name] || ''} />}
    </svg>
  );
}

/* A real image that covers its container. The card owns the failure state via
   `onFail` so it can drop the whole media region (not just the <img>) when the
   URL 404s — leaving a clean text-only card with no blank space. */
function CoverImage({ src, variant, onFail }) {
  return (
    <img className={`dd-img dd-img--${variant}`} src={src} alt="" loading="lazy"
      decoding="async" onError={onFail} />
  );
}

/* "Why it matters to you" — one quiet teaching line. */
function WhyLine({ text, ondark }) {
  if (!text) return null;
  return (
    <p className={`dd-why${ondark ? ' dd-why--ondark' : ''}`}>
      <span className="dd-why__label">Why this</span>{text}
    </p>
  );
}

/* Share to WhatsApp / native sheet. */
function ShareButton({ item, ondark }) {
  return (
    <button type="button" className={`dd-sharebtn${ondark ? ' dd-sharebtn--ondark' : ''}`}
      aria-label="Share" title="Share"
      onClick={(e) => { e.stopPropagation(); window.DDShare(item); }}>
      <LineIcon name="share" size={ondark ? 18 : 16} />
    </button>
  );
}

/* Big hero card. With an image it's full-bleed with the headline over a scrim;
   without one it falls back to a calm text feature on card surface (dark ink). */
function FeatureCard({ item, onOpen, onRead, onSave }) {
  const DS = window.DailyDigestDesignSystem_c5ce8c;
  const m = KIND_META[item.kind] || KIND_META.news;
  const saved = item.status === 'saved';
  const [imgOk, setImgOk] = useCardState(!!item.image);
  const showImg = !!item.image && imgOk;
  return (
    <article className={`dd-feature${showImg ? '' : ' dd-feature--noimg'}`}
      data-kind={item.kind} data-status={item.status}>
      <button className="dd-feature__hit" onClick={() => onOpen(item)} aria-label={`Read: ${item.title}`} />
      {showImg && <CoverImage src={item.image} variant="feature" onFail={() => setImgOk(false)} />}
      <div className="dd-feature__scrim" />
      <div className="dd-feature__body">
        <span className="dd-eyebrow dd-eyebrow--ondark">Top of your digest</span>
        <h2 className="dd-feature__title">{item.title}</h2>
        <p className="dd-feature__excerpt">{item.summary || item.raw_text}</p>
        <WhyLine text={item.why} ondark={showImg} />
        <div className="dd-feature__meta">
          <span className="dd-feature__kind">{m.label}</span>
          <span className="dd-dot" /> {item.source}
          <span className="dd-dot" /> {relTime(item.published_ts)}
          <span className="dd-dot" /> {readMins(item.raw_text)} min read
        </div>
      </div>
      <div className="dd-feature__actions">
        <ShareButton item={item} ondark={showImg} />
        <button className="dd-fbtn" data-on={saved} onClick={(e) => { e.stopPropagation(); onSave(item); }}
          aria-label={saved ? 'Saved' : 'Save'}>
          <DS.Icon name={saved ? 'bookmark-check' : 'bookmark'} size={18} />
        </button>
      </div>
    </article>
  );
}

/* 0-10 editorial score. The reason is the editor's one-line justification. */
function Score({ item }) {
  if (item.ai_score == null) return null;
  return (
    <span className="dd-score" data-high={item.ai_score >= 8} title={item.reason || 'Editorial score'}
      aria-label={`Score ${item.ai_score} out of 10`}>
      {Number(item.ai_score).toFixed(1).replace(/\.0$/, '')}
    </span>
  );
}

/* One compact line item inside a section panel. */
function Row({ item, onOpen, onRead, onSave, onOpenSource }) {
  const { IconButton } = window.DailyDigestDesignSystem_c5ce8c;
  const read = item.status === 'read';
  const saved = item.status === 'saved';
  const [imgOk, setImgOk] = useCardState(!!item.image);
  const text = item.why || item.summary || item.raw_text;
  const byline = item.kind === 'repo' ? '' : item.author;
  const due = item.extra && item.extra.deadline;
  return (
    <article className="dd-row" data-status={item.status}>
      <div className="dd-row__body">
        <h3 className="dd-row__title">
          <button className="dd-row__titlebtn" onClick={() => onOpen(item)}>{item.title}</button>
        </h3>
        {text && <p className="dd-row__text">{text}</p>}
        <div className="dd-row__meta">
          <span className="dd-row__source">{item.source}</span>
          {item.also && <span>+ {item.also.length} more</span>}
          {byline && byline !== item.source && <span className="dd-row__author">{byline}</span>}
          {due ? <span className="dd-row__due">Due {due}</span> : <span>{relTime(item.published_ts)}</span>}
          {item.points > 0 && <span>{item.points} points</span>}
          <span className="dd-row__actions">
            <IconButton icon={read ? 'check-circle' : 'check'} label={read ? 'Mark unread' : 'Mark read'}
              active={read} accent onClick={() => onRead(item)} />
            <IconButton icon={saved ? 'bookmark-check' : 'bookmark'} label={saved ? 'Remove from saved' : 'Save'}
              active={saved} onClick={() => onSave(item)} />
            <IconButton icon="external-link" label="Open source" onClick={() => onOpenSource(item)} />
          </span>
        </div>
      </div>
      {item.image && imgOk && (
        <button className="dd-row__media" onClick={() => onOpen(item)} tabIndex={-1} aria-hidden="true">
          <CoverImage src={item.image} variant="thumb" onFail={() => setImgOk(false)} />
        </button>
      )}
      <Score item={item} />
    </article>
  );
}

/* A titled panel holding every item of one kind. */
function Section({ kind, label, icon, items, ...handlers }) {
  const { Icon } = window.DailyDigestDesignSystem_c5ce8c;
  return (
    <section className="dd-sec" data-kind={kind} aria-label={label}>
      <header className="dd-sec__head">
        <Icon name={icon} size={18} /><h2>{label}</h2><span>{items.length}</span>
      </header>
      <div className="dd-sec__panel">
        {items.map((item) => <Row key={item.id} item={item} {...handlers} />)}
      </div>
    </section>
  );
}

/* The day at a glance: a short linked brief beside the to-do and what was sifted. */
function Brief({ brief, todo, stats, items, onOpen }) {
  const byId = Object.fromEntries(items.map((i) => [i.id, i]));
  const linked = (text) => text.split(/(\[[^\]]+\]\(#\w+\))/).map((part, i) => {
    const m = part.match(/^\[([^\]]+)\]\(#(\w+)\)$/);
    if (!m) return part;
    const item = byId[m[2]];
    return item ? <button key={i} className="dd-brief__link" onClick={() => onOpen(item)}>{m[1]}</button> : m[1];
  });
  const rows = [
    ['New items sifted', stats && stats.considered], ['Picked for you', items.length],
    ['Sources', new Set(items.map((i) => i.source)).size],
  ].filter(([, n]) => n);
  return (
    <section className={`dd-brief${brief.text ? '' : ' dd-brief--slim'}`} aria-label="Today’s brief">
      {brief.text && (
        <div className="dd-brief__main">
          {brief.headline && <h2>{brief.headline}</h2>}
          {brief.text.split(/\n{2,}/).map((p, i) => <p key={i}>{linked(p)}</p>)}
        </div>
      )}
      <aside className="dd-brief__side">
        {todo && (
          <div className="dd-brief__todo">
            <div className="dd-brief__todohead">
              <h3>Do this today</h3>
              <button type="button" className="dd-sharebtn" aria-label="Share to-do" title="Share to-do"
                onClick={() => window.DDShareText('Today’s to-do — ' + todo)}>
                <LineIcon name="share" size={15} />
              </button>
            </div>
            <p>{todo}</p>
          </div>
        )}
        <dl>{rows.map(([k, n]) => <div key={k}><dt>{k}</dt><dd>{n}</dd></div>)}</dl>
      </aside>
    </section>
  );
}

Object.assign(window, {
  ddRelTime: relTime, ddReadMins: readMins, ddInitials: initials,
  DD_KIND_META: KIND_META, DDLineIcon: LineIcon,
  FeatureCard, Section, Brief, Score,
});

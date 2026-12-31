const $ = id => document.getElementById(id);
const read = (key, fallback) => {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
};
const save = (key, value) => {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {}
};
const sid = (() => {
  let id = read('sid', '');
  if (!/^[A-Za-z0-9_-]{16,64}$/.test(id)) {
    const bytes = new Uint8Array(18);
    crypto.getRandomValues(bytes);
    id = btoa(String.fromCharCode(...bytes))
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/, '');
    save('sid', id);
  }
  return id;
})();
const api = (path, options = {}) =>
  fetch(path, { ...options, headers: { ...(options.headers || {}), 'X-Plate-Session': sid } });
const many = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
function h(tag, props, ...kids) {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...kids.filter(k => k != null));
  return el;
}

const STATES = {
  SABAH: ['BEAUFORT', 'KENINGAU', 'KOTA KINABALU', 'KUDAT', 'LAHAD DATU', 'SANDAKAN', 'TAWAU'],
  SARAWAK: [
    'BETONG',
    'BINTULU',
    'KAPIT',
    'KOTA SAMARAHAN',
    'KUCHING',
    'LAWAS',
    'LIMBANG',
    'MIRI',
    'MUKAH',
    'SARIKEI',
    'SIBU',
    'SRI AMAN',
  ],
};
const stateOf = area => Object.keys(STATES).find(s => STATES[s].includes(area)) || '';
const nice = area =>
  area
    .replace(/^WILAYAH PERSEKUTUAN /, '')
    .toLowerCase()
    .replace(/(^|\s)\S/g, c => c.toUpperCase());
const place = areas =>
  [...new Set(areas.map(stateOf))]
    .map(
      state =>
        areas
          .filter(a => stateOf(a) === state)
          .map(nice)
          .join(' / ') + (state && `, ${nice(state)}`),
    )
    .join(' / ');
const clock = seconds => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
function when(seconds) {
  const d = new Date(seconds * 1000),
    time = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  return d.toDateString() === new Date().toDateString()
    ? time
    : `${d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}, ${time}`;
}
const ICONS = {
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
  save: '<path d="M6 4h12v16l-6-4.5L6 20z"/>',
  list: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  grid: '<path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z"/>',
};

let app = null,
  down = false;
let draft = { numbers: [], areas: [], prefix: '', ...read('draft', {}) };
let view = { layout: 'grid', sort: 'found', group: '', ...read('view', {}) };
let recent = read('recent', []),
  shortlist = read('shortlist', []),
  knownAreas = read('areas', []);
let filter = { text: '', number: '', saved: false };

// ---- search box --------------------------------------------------------

function problem(text) {
  $('problem').textContent = text;
  $('problem').hidden = !text;
}

function addNumbers(text) {
  problem('');
  for (const part of text.split(/[\s,]+/).filter(Boolean)) {
    if (!/^\d{1,4}$/.test(part) || !+part) {
      problem(`"${part}" isn't a number from 1 to 9999.`);
      continue;
    }
    const number = String(+part);
    if (draft.numbers.includes(number)) continue;
    if (draft.numbers.length === 5) {
      problem('You can search up to 5 numbers at once.');
      break;
    }
    draft.numbers.push(number);
  }
  $('digits').value = '';
  drawForm();
}

function drawForm() {
  save('draft', draft);
  $('chips')
    .querySelectorAll('.plate')
    .forEach(e => e.remove());
  for (const n of draft.numbers) {
    $('digits').before(
      h(
        'span',
        { className: 'plate' },
        n,
        h('button', {
          type: 'button',
          textContent: '×',
          ariaLabel: `Remove ${n}`,
          onclick: () => {
            draft.numbers = draft.numbers.filter(x => x !== n);
            problem('');
            drawForm();
            $('digits').focus();
          },
        }),
      ),
    );
  }
  $('digits').placeholder = draft.numbers.length
    ? draft.numbers.length < 5
      ? 'Add another'
      : ''
    : 'Type a number, like 88 or 1234';
  const only = draft.areas;
  $('picked').textContent = !only.length ? 'All areas' : only.length === 1 ? nice(only[0]) : `${only.length} areas`;
  if ($('prefix').value.toUpperCase() !== draft.prefix) $('prefix').value = draft.prefix;
  $('reset').hidden = !only.length && !draft.prefix;
  drawPanel();
  $('recent').hidden = !recent.length;
  $('recent').replaceChildren(
    h('span', { className: 'soft' }, 'Recent'),
    ...recent.map(r =>
      h(
        'button',
        {
          type: 'button',
          className: 'link num',
          onclick: () => {
            draft = structuredClone(r);
            problem('');
            drawForm();
            $('digits').focus();
          },
        },
        [
          r.numbers.join(' '),
          r.prefix,
          r.areas.length ? (r.areas.length === 1 ? nice(r.areas[0]) : `${r.areas.length} areas`) : '',
        ]
          .filter(Boolean)
          .join(' · '),
      ),
    ),
    h(
      'button',
      {
        type: 'button',
        className: 'link',
        onclick: () => {
          save('recent', (recent = []));
          drawForm();
        },
      },
      'Clear',
    ),
  );
}

function drawPanel() {
  if (!knownAreas.length)
    return $('panel').replaceChildren(h('span', { className: 'soft' }, 'Connect to mySIKAP once to load its areas.'));
  const scroll = $('panel').scrollTop,
    focused = document.activeElement?.dataset?.key;
  const box = (label, areas, all) => {
    const on = areas.filter(a => draft.areas.includes(a)).length;
    const input = h('input', {
      type: 'checkbox',
      checked: on === areas.length,
      indeterminate: on > 0 && on < areas.length,
    });
    input.dataset.key = label;
    input.onchange = () => {
      const rest = draft.areas.filter(a => !areas.includes(a));
      draft.areas = input.checked ? knownAreas.filter(a => rest.includes(a) || areas.includes(a)) : rest;
      drawForm();
    };
    return h('label', { className: all ? 'all' : '' }, input, label);
  };
  const groups = [
    ['Peninsular Malaysia', knownAreas.filter(a => !stateOf(a))],
    ...Object.keys(STATES).map(s => [nice(s), knownAreas.filter(a => stateOf(a) === s)]),
  ];
  $('panel').replaceChildren(
    ...groups
      .filter(([, areas]) => areas.length)
      .map(([name, areas]) =>
        h('fieldset', { ariaLabel: name }, box(`All ${name}`, areas, true), ...areas.map(a => box(nice(a), [a]))),
      ),
  );
  $('panel').scrollTop = scroll;
  if (focused) [...$('panel').querySelectorAll('input')].find(i => i.dataset.key === focused)?.focus();
}

$('chips').onclick = e => {
  if (e.target === $('chips')) $('digits').focus();
};
$('digits').oninput = () => {
  const text = $('digits').value;
  if (/[\s,]/.test(text) || /^\d{4,}$/.test(text)) addNumbers(text);
};
$('digits').onpaste = e => {
  e.preventDefault();
  addNumbers($('digits').value + e.clipboardData.getData('text'));
};
$('digits').onkeydown = e => {
  if (e.key !== 'Backspace' || $('digits').value || !draft.numbers.length) return;
  e.preventDefault();
  const last = draft.numbers.pop();
  problem('');
  drawForm();
  $('digits').value = last.slice(0, -1);
};
$('prefix').oninput = () => {
  draft.prefix = $('prefix').value.trim().toUpperCase();
  save('draft', draft);
  $('reset').hidden = !draft.areas.length && !draft.prefix;
};
$('reset').onclick = () => {
  draft.areas = [];
  draft.prefix = '';
  $('prefix').value = '';
  drawForm();
};
document.addEventListener('click', e => {
  if (e.target.isConnected)
    document.querySelectorAll('.pop[open]').forEach(p => {
      if (!p.contains(e.target)) p.open = false;
    });
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape')
    document.querySelectorAll('.pop[open]').forEach(p => {
      p.open = false;
      p.firstElementChild.focus();
    });
  if (e.key === '/' && !e.metaKey && !e.ctrlKey && !/INPUT|SELECT/.test(document.activeElement.tagName)) {
    e.preventDefault();
    $('digits').focus();
  }
});

$('form').onsubmit = async e => {
  e.preventDefault();
  if ($('digits').value.trim()) {
    addNumbers($('digits').value);
    if (!$('problem').hidden) return;
  }
  if (!app || app.state !== 'ready' || app.search.running || app.search.queued) return;
  if (!draft.numbers.length) {
    problem('Enter a number first.');
    return $('digits').focus();
  }
  const same = r =>
    JSON.stringify([r.numbers, r.areas, r.prefix]) === JSON.stringify([draft.numbers, draft.areas, draft.prefix]);
  if (
    await act('/api/search', {
      digits: draft.numbers.join(' '),
      areas: draft.areas,
      prefixes: draft.prefix.split(/[\s,]+/).filter(Boolean),
    })
  ) {
    save('recent', (recent = [structuredClone(draft), ...recent.filter(r => !same(r))].slice(0, 6)));
    filter = { text: '', number: '', saved: false };
    $('filter').value = '';
    drawForm();
    draw();
  }
};

// ---- server ------------------------------------------------------------

async function act(path, body) {
  problem('');
  let ok = false;
  try {
    const r = await api(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    ok = r.ok;
    if (!ok) {
      const { detail } = await r.json().catch(() => ({}));
      problem(typeof detail === 'string' ? detail : 'That request failed.');
    }
  } catch {
    problem('Plate Finder is not responding.');
  }
  await poll();
  return ok;
}

async function poll() {
  try {
    app = await (await api('/api/status')).json();
    down = false;
    if (app.areas.length && String(app.areas) !== String(knownAreas)) {
      save('areas', (knownAreas = app.areas));
      drawPanel();
    }
  } catch {
    down = true;
  }
  draw();
}

$('login').onclick = () => act('/api/login');
$('stop').onclick = () => act('/api/stop');
$('resume').onclick = () => {
  const s = app.search;
  act('/api/search', { digits: s.numbers.join(' '), areas: s.only, prefixes: s.prefixes, resume: true });
};

// ---- status ------------------------------------------------------------

function setText(id, text) {
  if ($(id).textContent !== text) $(id).textContent = text;
}

function sessionLabel(state, { running, queued, resuming }) {
  if (queued) return ['warn', 'Waiting to search'];
  if (running) return ['ok', 'mySIKAP connected'];
  if (resuming && state !== 'ready') {
    const reconnecting = app.auto_login && ['login', 'opening'].includes(state);
    return ['warn', reconnecting ? 'Reconnecting' : 'Session expired'];
  }
  return {
    down: ['bad', 'App stopped'],
    offline: ['', 'Not connected'],
    login: ['warn', 'Waiting for login'],
    opening: ['warn', 'Connecting'],
    ready: ['ok', 'mySIKAP connected'],
    expired: ['warn', 'Session expired'],
  }[state];
}

function draw() {
  const state = down ? 'down' : app.state,
    s = app?.search;
  const running = !down && s?.running,
    queued = !down && s?.queued,
    busy = running || queued;
  const resuming = !down && app.resuming,
    searched = !!s?.numbers.length;
  const [tone, label] = sessionLabel(state, { running, queued, resuming });
  $('dot').className = 'dot ' + tone;
  setText('session', label);
  $('login').hidden = !['offline', 'expired'].includes(state);
  $('go').disabled = state !== 'ready' || busy;
  document.body.classList.toggle('searched', searched);
  drawNotice(queued ? 'queued' : running ? 'running' : state, resuming, searched);
  $('progress').hidden = !searched;
  if (searched) drawProgress(s, running, state, resuming, queued);
  drawResults(s, busy);
}

// The one-line message under the search box, as [title, text]. Nothing to say: [].
function noticeFor(state, resuming, searched) {
  const auto = app?.auto_login,
    note = app?.note ? app.note + ' ' : '';
  if (state === 'down')
    return [
      'Plate Finder has stopped.',
      'Start it again with "make run" in its folder. This page reconnects by itself.',
    ];
  if (state === 'queued')
    return ['Waiting for another search to finish.', 'Yours starts automatically when the current search ends.'];
  if (state === 'offline' && resuming) {
    return [
      'The session expired.',
      auto
        ? `${note}Press Connect to reconnect and continue the search.`
        : 'Press Connect and log in to continue the search.',
    ];
  }
  if (state === 'offline') {
    return [
      'Connect to mySIKAP to search.',
      note + (auto ? 'Press Connect to reconnect.' : 'Press Connect, then log in in the Chrome window that opens.'),
    ];
  }
  if (['login', 'opening'].includes(state) && resuming) {
    return [
      'Reconnecting to mySIKAP.',
      auto
        ? 'Your search continues where it stopped.'
        : 'Log in again in the mySIKAP window. The search then continues where it stopped.',
    ];
  }
  if (state === 'login') {
    return auto
      ? ['Connecting to mySIKAP.', 'This page updates by itself.']
      : ['Finish logging in.', 'Use the mySIKAP window that opened. This page updates by itself.'];
  }
  if (state === 'opening') return ['Opening the plate search.', app.note || 'This takes a few seconds.'];
  if (state === 'ready' && !searched)
    return ['', 'Enter up to five numbers. Matches appear as soon as they are found.'];
  return [];
}

let noticed = '';
function drawNotice(state, resuming, searched) {
  const [title, text] = noticeFor(state, resuming, searched);
  if (noticed === String([title, text])) return;
  noticed = String([title, text]);
  $('notice').hidden = !text;
  if (text) $('notice').replaceChildren(h('p', {}, title ? h('strong', {}, title + ' ') : null, text));
}

let detailed = '';
function drawProgress(s, running, state, resuming, queued) {
  const count = state => s.areas.filter(a => a.state === state).length;
  const pending = count('pending'),
    retry = count('retry'),
    done = count('done'),
    total = s.areas_total;
  const active = running || queued;
  const broke = s.error && !resuming && !active;
  // Every number here counts areas that gave a full answer, so it only ever goes up, also while retrying.
  const checked = `${done} of ${many(total, 'area')} checked`;
  const finished = !active && !pending;
  $('progress').className = active ? 'running' : s.complete ? 'complete' : '';
  setText(
    'lead',
    queued
      ? 'Waiting for another search to finish'
      : running
        ? app.stopping
          ? 'Stopping'
          : s.current
            ? `Checking ${nice(s.current)}`
            : 'Starting'
        : s.complete
          ? `Checked ${total === 1 ? nice(s.areas[0].name) : `all ${total} areas`}`
          : finished
            ? 'Finished'
            : resuming
              ? 'Session expired'
              : broke
                ? 'Search interrupted'
                : 'Stopped',
  );
  $('stats').replaceChildren(
    ...[
      s.complete ? null : checked,
      finished ? null : `${s.found.length} ${s.found.length === 1 ? 'match' : 'matches'}`,
      clock(s.elapsed),
    ]
      .filter(Boolean)
      .map(text => h('span', {}, text)),
    ...(retry
      ? [h('span', { className: 'warn' }, `${many(retry, 'area')} ${retry === 1 ? 'requires' : 'require'} retry`)]
      : []),
  );
  $('stop').hidden = !active;
  $('stop').disabled = !!app.stopping;
  $('resume').hidden = active || s.complete || state !== 'ready';
  setText('resume', pending ? 'Resume' : 'Retry');
  $('bar').max = total || 1;
  $('bar').value = done;

  const key = JSON.stringify([s.areas, s.unknown, s.error, s.unavailable]);
  if (key === detailed) return;
  detailed = key;
  const LABEL = { pending: 'Not reached', searching: 'Checking', done: 'Checked', retry: 'Requires retry' };
  const TONE = { done: 'ok', retry: 'warn', searching: '', pending: '' };
  const series = s.areas.reduce((n, a) => n + a.series_done, 0);
  $('tally').textContent =
    `Areas: ${done} checked, ${retry} to retry, ${pending} not reached. Series opened: ${series}. ` +
    `mySIKAP answered "not available" ${s.unavailable} ${s.unavailable === 1 ? 'time' : 'times'}; a series shared by two areas is asked in both.`;
  const failed = [...new Set(s.unknown.map(u => u.area))];
  $('issues').hidden = !failed.length;
  $('affected').replaceChildren(
    ...failed.map(area => {
      const plates = s.unknown.filter(u => u.area === area);
      return h(
        'li',
        {},
        `${nice(area)}: ${plates.some(u => !u.plate) ? 'its series list could not be read' : plates.map(u => u.plate).join(', ')}`,
      );
    }),
  );
  $('areas').replaceChildren(
    ...s.areas.map(a =>
      h(
        'li',
        { className: a.state },
        h('span', { className: 'dot ' + TONE[a.state] }),
        nice(a.name),
        h(
          'span',
          { className: 'num' },
          a.state === 'searching' && a.series_total ? `${a.series_done} of ${a.series_total} series` : LABEL[a.state],
        ),
      ),
    ),
  );
  const raw = [s.error, ...s.unknown.map(u => `${u.area} | ${u.plate || '(all series)'} | ${u.why}`)]
    .filter(Boolean)
    .join('\n');
  $('raw').hidden = !raw;
  $('technical').textContent = raw;
}

$('more').onclick = () => {
  $('details').hidden = !$('details').hidden;
  $('more').ariaExpanded = String(!$('details').hidden);
};

// ---- results -----------------------------------------------------------

function toast(text) {
  $('toast').textContent = text;
  $('toast').classList.add('on');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => $('toast').classList.remove('on'), 1600);
}

async function copy(plate) {
  try {
    await navigator.clipboard.writeText(plate);
    toast(`Copied ${plate}`);
  } catch {
    toast('Your browser blocked copying');
  }
}

const price = r => 'RM' + r.price.replace(/\.00$/, '');
const pressed = r => h('span', { className: 'plate pressed' + (r.plate.length > 8 ? ' long' : '') }, r.plate);
const svg = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;

function buy(r) {
  const facts = [
    ['Category', 'Nombor Pendaftaran Semasa'],
    ['Area', place(r.areas)],
    ['Series', r.prefix],
    ['Number', r.number],
    ...(r.suffix ? [['Suffix', r.suffix]] : []),
    ['Price', `${price(r)} when checked at ${when(r.checked_at)}`],
  ];
  $('buy').replaceChildren(
    pressed(r),
    h('p', {}, 'On mySIKAP, open Kenderaan, then Tempahan No. Pendaftaran, and choose:'),
    h('dl', {}, ...facts.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
    h(
      'p',
      { className: 'soft' },
      "This plate isn't reserved. Logging in to mySIKAP in another window may end the session this app is using.",
    ),
    h(
      'div',
      { className: 'row' },
      h(
        'a',
        { className: 'btn main', href: 'https://public.jpj.gov.my/public/', target: '_blank', rel: 'noreferrer' },
        'Open mySIKAP',
      ),
      h('button', { className: 'btn', type: 'button', onclick: () => $('buy').close() }, 'Close'),
    ),
  );
  $('buy').showModal();
}

function item(r, current) {
  const kept = shortlist.some(x => x.plate === r.plate);
  const icon = (name, label, props) => {
    const b = h('button', {
      type: 'button',
      className: 'icon',
      ariaLabel: `${label} ${r.plate}`,
      title: label,
      ...props,
    });
    b.dataset.key = name + r.plate;
    b.innerHTML = svg(name);
    return b;
  };
  return h(
    'li',
    { className: 'item' },
    pressed(r),
    h('span', { className: 'where' }, place(r.areas)),
    h('span', { className: 'price num' }, price(r)),
    h(
      'span',
      { className: 'time num' + (current ? '' : ' stale') },
      `${current ? 'Checked' : 'Was available'} ${when(r.checked_at)}`,
    ),
    h(
      'div',
      { className: 'actions' },
      icon('copy', 'Copy', { onclick: () => copy(r.plate) }),
      icon('save', kept ? 'Remove from shortlist' : 'Add to shortlist', {
        ariaPressed: String(kept),
        onclick: () => {
          shortlist = kept ? shortlist.filter(x => x.plate !== r.plate) : [...shortlist, r];
          save('shortlist', shortlist);
          toast(kept ? 'Removed from shortlist' : 'Added to shortlist');
          draw();
        },
      }),
      h(
        'button',
        {
          type: 'button',
          className: 'btn',
          ariaLabel: `Buy ${r.plate} on mySIKAP`,
          title: 'How to buy it on mySIKAP',
          onclick: () => buy(r),
        },
        'Buy',
      ),
    ),
  );
}

// Put these nodes in the parent without touching the ones already in place, so a
// new match never interrupts a click, hover or focus on an existing plate.
function arrange(parent, nodes) {
  nodes.forEach((node, i) => {
    if (parent.children[i] !== node) parent.insertBefore(node, parent.children[i] || null);
  });
  while (parent.children.length > nodes.length) parent.lastChild.remove();
}

let drawn = '',
  shown = [],
  items = new Map(),
  sections = new Map();
function drawResults(s, running) {
  const found = s?.found || [],
    searched = !!s?.numbers.length;
  $('results').hidden = !searched && !shortlist.length;
  if (!searched && shortlist.length) filter.saved = true;
  const key = JSON.stringify([
    found,
    shortlist,
    filter,
    view,
    running,
    s?.complete,
    s?.numbers,
    s?.areas.map(a => a.state),
  ]);
  if (key === drawn) return;
  drawn = key;

  const fresh = r => found.find(f => f.plate === r.plate);
  const all = filter.saved ? shortlist.map(r => fresh(r) || r) : found;
  const numbers = [...new Set(all.map(r => r.number))].sort((a, b) => a - b);
  if (filter.number && !numbers.includes(filter.number)) filter.number = '';
  const q = filter.text.trim().toUpperCase();
  const rows = all.filter(
    r =>
      (!filter.number || r.number === filter.number) &&
      (!q || r.prefix.startsWith(q) || r.areas.some(a => a.includes(q) || stateOf(a).includes(q))),
  );
  if (view.sort !== 'found') {
    if ($('list').matches(':hover, :focus-within')) {
      // Someone is using the list: keep its order, add new plates at the end, and sort once they leave.
      const spot = r => {
        const i = shown.indexOf(r.plate);
        return i < 0 ? Infinity : i;
      };
      rows.sort((a, b) => spot(a) - spot(b) || 0);
      drawn = '';
    } else {
      rows.sort(
        (a, b) =>
          (view.sort === 'area' ? a.areas[0].localeCompare(b.areas[0]) : 0) ||
          a.plate.localeCompare(b.plate, 'en', { numeric: true }),
      );
    }
  }
  shown = rows.map(r => r.plate);

  const filtering = !!q || !!filter.number;
  const wanted = s?.numbers.length > 1 ? `${s.numbers.slice(0, -1).join(', ')} or ${s.numbers.at(-1)}` : s?.numbers[0];
  setText(
    'count',
    filtering
      ? `${rows.length} of ${many(all.length, 'plate')}`
      : filter.saved
        ? many(shortlist.length, 'shortlisted plate')
        : found.length
          ? `${many(found.length, 'plate')} available`
          : s.complete
            ? `No plates available for ${wanted}`
            : 'No matches found yet',
  );
  $('tools').hidden = !found.length && !shortlist.length;
  $('numbers').hidden = numbers.length < 2;
  $('number').replaceChildren(
    h('option', { value: '' }, 'All numbers'),
    ...numbers.map(n => h('option', { value: n }, n)),
  );
  $('number').value = filter.number;
  $('sort').value = view.sort;
  $('group').value = view.group;
  setText('sifted', filtering ? 'Filtered' : 'Filter and sort');
  $('saved').innerHTML = svg('save');
  $('saved').append(h('span', { className: 'num' }, shortlist.length));
  $('saved').title = $('saved').ariaLabel = filter.saved ? 'Show all matches' : `Show shortlist (${shortlist.length})`;
  $('saved').ariaPressed = String(filter.saved);
  $('saved').hidden = (!shortlist.length && !filter.saved) || !searched;
  $('layout').innerHTML = svg(view.layout === 'grid' ? 'list' : 'grid');
  $('layout').title = $('layout').ariaLabel = view.layout === 'grid' ? 'Show as list' : 'Show as grid';

  const unsure = s?.areas.filter(a => a.state !== 'done').length;
  $('empty').hidden = rows.length > 0;
  $('empty').replaceChildren(
    ...(rows.length
      ? []
      : filtering
        ? [
            'Nothing matches this filter. ',
            h('button', { type: 'button', className: 'link', onclick: clearFilter }, 'Clear filter'),
          ]
        : filter.saved
          ? ['Bookmark a plate to keep it here.']
          : running
            ? ['Plates appear here as soon as they are found.']
            : unsure
              ? [`${many(unsure, 'area')} still ${unsure === 1 ? "hasn't" : "haven't"} given a full answer.`]
              : [
                  `mySIKAP isn't offering ${s.numbers.length > 1 ? 'them' : 'it'} ${s.only.length || s.prefixes.length ? 'with these filters' : 'in any area'} right now. Try another number.`,
                ]),
  );

  const focused = document.activeElement?.dataset?.key;
  const node = r => {
    const mark = JSON.stringify([r, !!fresh(r), shortlist.some(x => x.plate === r.plate)]);
    if (items.get(r.plate)?.mark !== mark) items.set(r.plate, { mark, el: item(r, !!fresh(r)) });
    return items.get(r.plate).el;
  };
  const groups = new Map();
  for (const r of rows) {
    const name = view.group === 'number' ? r.number : view.group === 'area' ? place(r.areas) : '';
    groups.set(name, [...(groups.get(name) || []), r]);
  }
  $('list').className = view.layout;
  arrange(
    $('list'),
    [...groups].map(([name, list]) => {
      if (!sections.has(name))
        sections.set(
          name,
          h('section', {}, h('h3', { className: 'group num', hidden: !name }, name), h('ul', { className: 'items' })),
        );
      arrange(sections.get(name).lastChild, list.map(node));
      return sections.get(name);
    }),
  );
  if (focused && document.activeElement?.dataset?.key !== focused)
    [...$('list').querySelectorAll('button')].find(b => b.dataset.key === focused)?.focus();
}

function clearFilter() {
  filter.text = filter.number = $('filter').value = '';
  draw();
}
$('filter').oninput = () => {
  filter.text = $('filter').value;
  draw();
};
$('number').onchange = () => {
  filter.number = $('number').value;
  draw();
};
$('saved').onclick = () => {
  filter.saved = !filter.saved;
  draw();
};
for (const id of ['sort', 'group'])
  $(id).onchange = () => {
    view[id] = $(id).value;
    save('view', view);
    draw();
  };
$('layout').onclick = () => {
  view.layout = view.layout === 'grid' ? 'list' : 'grid';
  save('view', view);
  draw();
};

// ---- run your own ------------------------------------------------------

$('own').onclick = () => $('host').showModal();
$('closehost').onclick = () => $('host').close();
$('copyprompt').onclick = async () => {
  try {
    await navigator.clipboard.writeText($('prompt').textContent);
    $('copyprompt').textContent = 'Copied';
  } catch {
    getSelection().selectAllChildren($('prompt'));
    $('copyprompt').textContent = 'Selected, now copy it';
  }
  setTimeout(() => ($('copyprompt').textContent = 'Copy prompt'), 2000);
};

// ---- start -------------------------------------------------------------

drawForm();
$('digits').focus();
poll();
setInterval(poll, 1000);

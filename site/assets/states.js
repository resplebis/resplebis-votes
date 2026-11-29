/* Res Plebis · Closer to Home: the national state legislatures map.
   Reads states/data/states.json (built from states.yml) and the shared U.S. map. No tracking. */
(function () {
  'use strict';
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const NAMES = {AL:'Alabama',AK:'Alaska',AZ:'Arizona',AR:'Arkansas',CA:'California',CO:'Colorado',CT:'Connecticut',DE:'Delaware',DC:'District of Columbia',FL:'Florida',GA:'Georgia',HI:'Hawaii',ID:'Idaho',IL:'Illinois',IN:'Indiana',IA:'Iowa',KS:'Kansas',KY:'Kentucky',LA:'Louisiana',ME:'Maine',MD:'Maryland',MA:'Massachusetts',MI:'Michigan',MN:'Minnesota',MS:'Mississippi',MO:'Missouri',MT:'Montana',NE:'Nebraska',NV:'Nevada',NH:'New Hampshire',NJ:'New Jersey',NM:'New Mexico',NY:'New York',NC:'North Carolina',ND:'North Dakota',OH:'Ohio',OK:'Oklahoma',OR:'Oregon',PA:'Pennsylvania',RI:'Rhode Island',SC:'South Carolina',SD:'South Dakota',TN:'Tennessee',TX:'Texas',UT:'Utah',VT:'Vermont',VA:'Virginia',WA:'Washington',WV:'West Virginia',WI:'Wisconsin',WY:'Wyoming'};
  const FIPS = {'01':'AL','02':'AK','04':'AZ','05':'AR','06':'CA','08':'CO','09':'CT','10':'DE','11':'DC','12':'FL','13':'GA','15':'HI','16':'ID','17':'IL','18':'IN','19':'IA','20':'KS','21':'KY','22':'LA','23':'ME','24':'MD','25':'MA','26':'MI','27':'MN','28':'MS','29':'MO','30':'MT','31':'NE','32':'NV','33':'NH','34':'NJ','35':'NM','36':'NY','37':'NC','38':'ND','39':'OH','40':'OK','41':'OR','42':'PA','44':'RI','45':'SC','46':'SD','47':'TN','48':'TX','49':'UT','50':'VT','51':'VA','53':'WA','54':'WV','55':'WI','56':'WY'};
  const FILL = {open: '#7A1F2B', next: '#C9A96E', planned: '#E8E2D6'};
  const INK = {open: '#FFFFFF', next: '#2B2210', planned: '#8A8178'};
  const WORD = {open: 'Open', next: 'Coming next', planned: 'Planned'};
  const LOWER = {MD: 'House of Delegates', VA: 'House of Delegates', WV: 'House of Delegates', NE: 'Legislature'};
  const SMALL = ['VT','NH','MA','RI','CT','NJ','DE','MD','DC'];
  const OFF = {FL:[12,4],LA:[-8,0],KY:[6,2],ID:[0,14],MN:[-6,0],VA:[8,4],WV:[-4,6],NC:[6,0],CA:[-10,0],NY:[6,0],TN:[0,2],HI:[-14,-14],MI:[6,10]};
  let INFO = {};
  const status = st => (INFO[st] && INFO[st].status) || 'planned';
  const getJSON = p => fetch(p, {cache: 'no-cache'}).then(r => { if (!r.ok) throw new Error(p); return r.json(); });

  function decodeTopo(topo, name) {
    const tf = topo.transform;
    const arcs = topo.arcs.map(a => { let x = 0, y = 0; return a.map(p => tf ? (x += p[0], y += p[1], [x * tf.scale[0] + tf.translate[0], y * tf.scale[1] + tf.translate[1]]) : p); });
    const arc = i => (i < 0 ? arcs[~i].slice().reverse() : arcs[i]);
    const ring = idx => idx.reduce((pts, i, k) => pts.concat(k ? arc(i).slice(1) : arc(i)), []);
    const area = r => { let s = 0; for (let i = 0, j = r.length - 1; i < r.length; j = i++) s += r[j][0] * r[i][1] - r[i][0] * r[j][1]; return s / 2; };
    const centroid = r => { let cx = 0, cy = 0, a = 0; for (let i = 0, j = r.length - 1; i < r.length; j = i++) { const f = r[j][0] * r[i][1] - r[i][0] * r[j][1]; a += f; cx += (r[j][0] + r[i][0]) * f; cy += (r[j][1] + r[i][1]) * f; } return [cx / (3 * a), cy / (3 * a)]; };
    return topo.objects[name].geometries.map(g => {
      const polys = g.type === 'Polygon' ? [g.arcs] : g.type === 'MultiPolygon' ? g.arcs : [];
      let d = '', best = null, bestA = 0;
      for (const poly of polys) poly.forEach((r, k) => { const pts = ring(r); d += 'M' + pts.map(p => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join('L') + 'Z'; const A = Math.abs(area(pts)); if (k === 0 && A > bestA) { bestA = A; best = pts; } });
      return {id: g.id, d, c: best ? centroid(best) : [0, 0]};
    });
  }

  function drawMap(atlas) {
    const svg = $('#map');
    let h = '<g>', lab = '<g>';
    for (const f of decodeTopo(atlas, 'states')) {
      const st = FIPS[f.id]; if (!st) continue; const s = status(st);
      h += '<path class="st ' + s + '" data-st="' + st + '" fill="' + FILL[s] + '" d="' + f.d + '"><title>' + NAMES[st] + ': ' + WORD[s] + '</title></path>';
      if (!SMALL.includes(st)) { const o = OFF[st] || [0, 0]; lab += '<text x="' + (f.c[0] + o[0]).toFixed(1) + '" y="' + (f.c[1] + o[1]).toFixed(1) + '" fill="' + INK[s] + '">' + st + '</text>'; }
    }
    svg.innerHTML = h + '</g>' + lab + '</g>';
    svg.classList.remove('loading');
    $('#chips').innerHTML = SMALL.map(st => { const s = status(st); return '<button type="button" class="chip-st" data-st="' + st + '" style="--f:' + FILL[s] + ';--i:' + INK[s] + (s === 'open' ? '' : ';cursor:default') + '" title="' + NAMES[st] + ': ' + WORD[s] + '">' + st + '</button>'; }).join('');
    const tip = $('#tip'), box = $('#map-box');
    svg.addEventListener('pointermove', e => {
      const p = e.target.closest('.st'); if (!p || e.pointerType === 'touch') { tip.classList.remove('on'); return; }
      const st = p.dataset.st, s = status(st);
      tip.innerHTML = '<b>' + NAMES[st] + '</b><span class="muted">' + (s === 'open' ? 'Open: click to see districts, lawmakers and votes' : WORD[s]) + '</span>';
      const r = box.getBoundingClientRect(); let x = e.clientX - r.left + 14; if (x + 220 > r.width) x = e.clientX - r.left - 220;
      tip.style.left = x + 'px'; tip.style.top = (e.clientY - r.top + 14) + 'px'; tip.classList.add('on');
    });
    svg.addEventListener('pointerleave', () => tip.classList.remove('on'));
  }
  function go(st) { if (INFO[st] && INFO[st].status === 'open' && INFO[st].url) location.href = INFO[st].url; }

  function renderRollout(rows) {
    const items = rows.map(r => '<li><span><b>' + esc(r.name) + '</b></span>' +
      (r.status === 'open' && r.url ? '<a class="go" href="' + esc(r.url) + '">Open ›</a>' : '<span class="pill ' + (r.status === 'next' ? 'next' : 'planned') + '">' + WORD[r.status] + '</span>') +
      (r.note ? '<span class="what">' + esc(r.note) + '</span>' : '') + '</li>');
    items.push('<li><span><b>The East Coast</b></span><span class="pill planned">Planned</span><span class="what">New Jersey and Pennsylvania north to Maine, and south to Florida</span></li>');
    items.push('<li><span><b>Then westward</b></span><span class="pill planned">Planned</span><span class="what">Until all 50 states are open</span></li>');
    $('#rollout').innerHTML = items.join('');
    const open = rows.filter(r => r.status === 'open' && r.url);
    $('#state-select').innerHTML = '<option value="">Choose a state…</option>' + open.map(r => '<option value="' + r.st + '">' + esc(r.name) + '</option>').join('');
  }

  // Address lookup for any U.S. address: the Census geocoder. It sends no CORS headers, so it is
  // called the way it supports for web pages (JSONP). Only the address typed is sent, to census.gov.
  function census(addr) {
    return new Promise((resolve, reject) => {
      const cb = 'rpGeo' + Date.now(), s = document.createElement('script');
      const t = setTimeout(() => { done(); reject(new Error('timeout')); }, 10000);
      function done() { clearTimeout(t); delete window[cb]; s.remove(); }
      window[cb] = d => { done(); resolve(d); };
      s.onerror = () => { done(); reject(new Error('network')); };
      s.src = 'https://geocoding.geo.census.gov/geocoder/geographies/onelineaddress?benchmark=Public_AR_Current&vintage=Current_Current&layers=56,58&format=jsonp&callback=' + cb + '&address=' + encodeURIComponent(addr);
      document.head.appendChild(s);
    });
  }
  function layer(g, re) { const k = Object.keys(g || {}).find(x => re.test(x)); return k && g[k][0]; }
  $('#lookup').addEventListener('submit', e => {
    e.preventDefault();
    const addr = $('#addr').value.trim(); if (!addr) return;
    const ans = $('#answer'); ans.hidden = false; ans.textContent = 'Looking up your districts…';
    census(addr).then(d => {
      const m = ((d.result || {}).addressMatches || [])[0];
      if (!m) { ans.textContent = 'No match for that address. Try adding the city and ZIP code.'; return; }
      const st = (m.matchedAddress.match(/, ([A-Z]{2}), \d{5}/) || [])[1];
      const up = layer(m.geographies, /Legislative Districts - Upper/), lo = layer(m.geographies, /Legislative Districts - Lower/);
      const where = [up && 'state senate district ' + up.BASENAME, lo && (LOWER[st] || 'state house') + ' district ' + lo.BASENAME].filter(Boolean).join(' and ');
      const name = NAMES[st] || st, s = status(st);
      let h = '<b>' + esc(m.matchedAddress) + '</b><br>' + (st === 'DC' ? 'You are in the District of Columbia.' : 'You are in ' + esc(name) + (where ? '’s ' + esc(where) : '') + '.');
      const n = x => x ? x.BASENAME.replace(/^0+/, '') : '';
      // Virginia-style pages (House and Senate districts drawn separately) take both districts: #h78-s14
      const sep = INFO[st] && INFO[st].layout === 'separate';
      const place = sep ? (up && lo ? 'h' + n(lo) + '-s' + n(up) : lo ? 'h' + n(lo) : up ? 's' + n(up) : '') : n(lo) || n(up);
      if (s === 'open' && INFO[st].url) h += '<br><a class="btn btn-primary" href="' + esc(INFO[st].url) + '#' + encodeURIComponent(place) + '">' + (st === 'DC' ? 'See your D.C. Councilmembers ›' : 'See your ' + esc(name) + ' lawmakers ›') + '</a>';
      else h += '<br>' + esc(name) + (s === 'next' ? ' is coming next.' : ' is not open yet.') + ' In the meantime: <a href="/">your members of Congress ›</a>';
      ans.innerHTML = h;
    }).catch(() => { ans.textContent = 'The Census address service did not answer. Please try again in a minute.'; });
  });
  document.addEventListener('click', e => { const t = e.target.closest('[data-st]'); if (t) go(t.dataset.st); });
  $('#state-select').addEventListener('change', e => go(e.target.value));

  Promise.all([getJSON('/states/data/states.json'), getJSON('/assets/us-states.json')]).then(([data, atlas]) => {
    data.states.forEach(r => { INFO[r.st] = r; });
    renderRollout(data.states);
    drawMap(atlas);
  }).catch(() => {
    $('#map-box').insertAdjacentHTML('afterend', '<p class="notice">The map could not be loaded right now. Please refresh the page in a minute.</p>');
  });
})();

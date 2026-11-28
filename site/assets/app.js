/* Res Plebis · Congressional Vote Map
   Loads the JSON files built each morning (data/…) and draws the highlights, map,
   state panel and vote list. No tracking, no third-party scripts. */
(function () {
  'use strict';

  // ---------------------------------------------------------------- constants
  const NAMES = {AL:'Alabama',AK:'Alaska',AZ:'Arizona',AR:'Arkansas',CA:'California',CO:'Colorado',CT:'Connecticut',DE:'Delaware',DC:'District of Columbia',FL:'Florida',GA:'Georgia',HI:'Hawaii',ID:'Idaho',IL:'Illinois',IN:'Indiana',IA:'Iowa',KS:'Kansas',KY:'Kentucky',LA:'Louisiana',ME:'Maine',MD:'Maryland',MA:'Massachusetts',MI:'Michigan',MN:'Minnesota',MS:'Mississippi',MO:'Missouri',MT:'Montana',NE:'Nebraska',NV:'Nevada',NH:'New Hampshire',NJ:'New Jersey',NM:'New Mexico',NY:'New York',NC:'North Carolina',ND:'North Dakota',OH:'Ohio',OK:'Oklahoma',OR:'Oregon',PA:'Pennsylvania',RI:'Rhode Island',SC:'South Carolina',SD:'South Dakota',TN:'Tennessee',TX:'Texas',UT:'Utah',VT:'Vermont',VA:'Virginia',WA:'Washington',WV:'West Virginia',WI:'Wisconsin',WY:'Wyoming',PR:'Puerto Rico',GU:'Guam',VI:'U.S. Virgin Islands',AS:'American Samoa',MP:'Northern Mariana Islands'};
  const FIPS = {'01':'AL','02':'AK','04':'AZ','05':'AR','06':'CA','08':'CO','09':'CT','10':'DE','11':'DC','12':'FL','13':'GA','15':'HI','16':'ID','17':'IL','18':'IN','19':'IA','20':'KS','21':'KY','22':'LA','23':'ME','24':'MD','25':'MA','26':'MI','27':'MN','28':'MS','29':'MO','30':'MT','31':'NE','32':'NV','33':'NH','34':'NJ','35':'NM','36':'NY','37':'NC','38':'ND','39':'OH','40':'OK','41':'OR','42':'PA','44':'RI','45':'SC','46':'SD','47':'TN','48':'TX','49':'UT','50':'VT','51':'VA','53':'WA','54':'WV','55':'WI','56':'WY'};
  // House seats per state, 2020 apportionment (used to list vacant seats)
  const SEATS = {AL:7,AK:1,AZ:9,AR:4,CA:52,CO:8,CT:5,DE:1,FL:28,GA:14,HI:2,ID:2,IL:17,IN:9,IA:4,KS:4,KY:6,LA:6,ME:2,MD:8,MA:9,MI:13,MN:8,MS:4,MO:8,MT:2,NE:3,NV:4,NH:2,NJ:12,NM:3,NY:26,NC:14,ND:1,OH:15,OK:5,OR:6,PA:17,RI:2,SC:7,SD:1,TN:9,TX:38,UT:4,VT:1,VA:11,WA:10,WV:2,WI:8,WY:1};
  const NONVOTING = new Set(['DC','PR','GU','VI','AS','MP']);
  const SMALL = ['VT','NH','MA','RI','CT','NJ','DE','MD','DC'];
  const TERR = ['PR','GU','VI','AS','MP'];
  const PARTY = {D:'Democrat',R:'Republican',I:'Independent',L:'Libertarian'};
  const CHN = {h:'House',s:'Senate'};
  // Diverging Yea/Nay scale (teal / brown, never party colors). Checked with a color-blindness
  // validator: worst pair 9.7 under protanopia, 17.0 with normal vision.
  const BIN = {
    ya:  {label:'All Yea',     fill:'#01665E', ink:'#FFFFFF'},
    ym:  {label:'Mostly Yea',  fill:'#4AA59C', ink:'#0E1E1C'},
    sp:  {label:'Divided',     fill:'#ECEAE6', ink:'#2A2420'},
    nm:  {label:'Mostly Nay',  fill:'#CC9A45', ink:'#2B2210'},
    na:  {label:'All Nay',     fill:'#8C510A', ink:'#FFFFFF'},
    none:{label:'No Yea or Nay votes', fill:'url(#hatch)', chip:'#F1EDE5', ink:'#5D554E'},
    nv:  {label:'No floor vote (D.C. and territories)', fill:'#F7F5F0', ink:'#8A8178'}
  };
  const VOTE_WORD = {Y:'Yea', N:'Nay', P:'Present', X:'Not voting', O:'Not in office'};
  const VOTE_ICON = {Y:'✓ ', N:'✕ '};
  const MON = ['Jan.','Feb.','March','April','May','June','July','Aug.','Sept.','Oct.','Nov.','Dec.'];
  const PAGE = 40;

  // ---------------------------------------------------------------- state
  const S = {state: null, vote: null, chamber: 'all', topic: 'all', q: '', shown: PAGE, all: false, open: new Set()};
  let META = {}, MEMBERS = [], TOPICS = [], TOPIC_NAME = {}, HL = {editor: [], watch: []}, HL_BY_ID = {};
  let INDEX = [], BYID = {}, CUR = null, paths = {}, OPEN_STATES = {};
  const voteCache = new Map(), stateCache = new Map(), stateData = new Map();

  // ---------------------------------------------------------------- helpers
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt = n => Number(n || 0).toLocaleString('en-US');
  function apDate(iso, year = true) { if (!iso) return ''; const [y, m, d] = iso.slice(0, 10).split('-').map(Number); return MON[m - 1] + ' ' + d + (year ? ', ' + y : ''); }
  const safeUrl = u => (/^https:\/\/[a-z0-9.-]+\.(gov|org|com)\//i.test(u || '') ? u : '#');
  function getJSON(path) { return fetch(path, {cache: 'no-cache'}).then(r => { if (!r.ok) throw new Error(path + ' ' + r.status); return r.json(); }); }
  function once(map, key, path) {
    if (!map.has(key)) map.set(key, getJSON(path).catch(e => { map.delete(key); throw e; }));
    return map.get(key);
  }
  const loadVote = id => once(voteCache, id, 'data/votes/' + id + '.json');
  const loadState = st => once(stateCache, st, 'data/states/' + st + '.json');
  const membersOf = (st, ch) => MEMBERS.filter(m => m.st === st && m.ch === ch);
  const newestId = ids => ids.slice().sort((a, b) => { const x = BYID[a], y = BYID[b]; return (y.date.localeCompare(x.date)) || (y.roll - x.roll); })[0];
  function storeGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function storeSet(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } }

  // ---------------------------------------------------------------- vote labels
  function shortResult(m) { const r = (m.result || '').match(/(Agreed to|Passed|Rejected|Confirmed|Failed|Not Agreed to|Sustained|Not Sustained|Guilty|Not Guilty)$/i); return r ? r[1] : m.result; }
  function stepLabel(m) {
    if (m.ch === 's' && m.vt) {
      const head = (m.amdt ? m.vt.replace(/\.$/, '') : m.vt.split(';')[0]).trim();
      if (head !== m.legis && !/, as amended$/i.test(head)) return head;
    }
    if (m.ch === 'h' && m.amdt) return 'Amendment (' + m.amdt + ')' + (m.amdtText ? ': ' + m.amdtText : '');
    const q = (m.q || '').replace(/^On (the )?/i, '');
    const s = q.charAt(0).toUpperCase() + q.slice(1).toLowerCase();
    return {'Passage of the bill': 'Passage', 'Concurrent resolution': 'Adoption of the resolution', 'Joint resolution': 'Passage of the joint resolution'}[s] || s;
  }
  // True when the Senate's short vote title is just the bill number ("H. Con. Res. 89", "H.R. 2347, as Amended")
  function bareMeasure(m) {
    const squash = s => (s || '').replace(/,?\s*as amended\.?$/i, '').replace(/[\s.]/g, '').toLowerCase();
    return squash(m.vt.split(';')[0]) === squash(m.legis);
  }
  function label(m) {
    const h = m.hl && HL_BY_ID[m.hl];
    if (h) return (h.short || h.headline) + (m.legis ? ' (' + m.legis + ')' : '') + ': ' + stepLabel(m);
    if (m.ch === 's' && m.vt && !bareMeasure(m)) return m.vt;
    if (m.ch === 'h' && m.amdt) return m.amdt + ' to ' + m.legis + (m.amdtText ? ': ' + m.amdtText : (m.title ? ' (' + m.title + ')' : ''));
    if (m.legis) return m.legis + (m.title ? ': ' + m.title : '');
    return m.title || m.q;
  }
  function majorityNote(m) {
    if (/2\/3/.test(m.type)) return 'Two-thirds majority required';
    if (/3\/5/.test(m.type)) return 'Three-fifths majority required';
    return '';
  }
  const resultLine = m => esc(m.result) + ' ' + fmt(m.tot[0]) + '–' + fmt(m.tot[1]);
  function badge(code, small) {
    const known = VOTE_WORD[code];
    return '<span class="badge ' + (known ? code : 'other') + (small ? ' sm' : '') + '">' + (VOTE_ICON[code] || '') + esc(known || code) + '</span>';
  }

  // ---------------------------------------------------------------- highlights
  function stepsHtml(card) {
    const steps = card.steps.filter(id => BYID[id]);
    const chambers = ['h', 's'].filter(ch => steps.some(id => BYID[id].ch === ch))
      .sort((a, b) => firstDate(steps, a).localeCompare(firstDate(steps, b)));
    let h = '';
    for (const ch of chambers) {
      const list = steps.filter(id => BYID[id].ch === ch);
      const long = list.length > 3;
      h += '<div class="ch-label">' + CHN[ch] + '</div><ol class="steps' + (long ? ' long' : '') + '">' + list.map(id => {
        const m = BYID[id];
        return '<li class="' + (id === S.vote ? 'on' : '') + '"><span class="d">' + apDate(m.date, false) + '</span>' +
          '<button type="button" class="step" data-vote="' + id + '" title="Show on the map">' + esc(stepLabel(m)) + '</button>' +
          '<span class="res"><b>' + esc(shortResult(m)) + '</b> ' + m.tot[0] + '–' + m.tot[1] + '</span></li>';
      }).join('') + '</ol>' + (long ? '<button type="button" class="linkish more-steps" data-more>Show all ' + list.length + ' ' + CHN[ch] + ' votes</button>' : '');
    }
    if (card.waiting) {
      h += '<div class="ch-label">' + CHN[card.waiting] + '</div><p class="pending">No vote yet. ' + CHN[card.waiting] +
        ' votes on this measure will appear here automatically the morning after they happen.</p>';
    }
    return h;
  }
  function firstDate(steps, ch) { return steps.filter(id => BYID[id].ch === ch).map(id => BYID[id].date).sort()[0]; }
  function renderHighlights() {
    $('#highlights-section').hidden = !HL.editor.length;
    $('#watch-section').hidden = !HL.watch.length;
    $('.layout').classList.toggle('no-watch', !HL.watch.length);
    $('#watchlist').innerHTML = HL.watch.map(c => {
      const steps = c.steps.filter(id => BYID[id]);
      const last = steps.length ? BYID[newestId(steps)] : null;
      const topic = c.topic && TOPIC_NAME[c.topic] ? esc(TOPIC_NAME[c.topic]) : 'Watchlist';
      const law = c.law ? '<p class="hl-law">Became law: ' + esc(c.law) + '</p>' : '';
      return '<article class="watch-item' + (steps.includes(S.vote) ? ' is-on' : '') + '"><div class="kicker">' + topic + '</div>' +
        '<h3 class="hl-title sm">' + esc((c.legis ? c.legis + ': ' : '') + c.title) + '</h3>' + stepsHtml(c) + law +
        (last ? '<div class="btn-row"><button type="button" class="btn btn-ghost btn-sm" data-vote="' + last.id + '">Show the latest vote on the map</button></div>' : '') +
        '</article>';
    }).join('');
    $('#highlights').innerHTML = HL.editor.map((c, i) => {
      const steps = c.steps.filter(id => BYID[id]);
      const last = steps.length ? BYID[newestId(steps)] : null;
      const topic = c.topic && TOPIC_NAME[c.topic] ? ' · ' + esc(TOPIC_NAME[c.topic]) : '';
      const law = c.law ? '<p class="hl-law">Became law: ' + esc(c.law) + '</p>' : '';
      return '<article class="card hl-card editor' + (i === 0 ? ' hl-lead' : '') + '"><div>' +
        '<div class="kicker">★ Editor’s highlight' + topic + '</div>' +
        '<h3 class="hl-title">' + esc(c.headline) + '</h3>' +
        (c.summary ? '<p class="summary"><span class="summary-label">Res Plebis summary</span>' + esc(c.summary) + '</p>' : '') +
        (c.note ? '<p class="hl-note">' + esc(c.note) + '</p>' : '') + law +
        (last ? '<div class="btn-row"><button type="button" class="btn btn-primary" data-vote="' + last.id + '">Show the latest vote on the map</button>' +
          '<a class="btn btn-ghost" href="' + esc(safeUrl(last.src)) + '" target="_blank" rel="noopener">Official record ↗</a></div>'
          : '<p class="pending">No roll call votes on this measure yet. They will appear here automatically.</p>') +
        '</div><div>' + stepsHtml(c) + '</div></article>';
    }).join('');
  }

  // ---------------------------------------------------------------- map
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
      for (const poly of polys) poly.forEach((r, k) => {
        const pts = ring(r);
        d += 'M' + pts.map(p => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join('L') + 'Z';
        const A = Math.abs(area(pts)); if (k === 0 && A > bestA) { bestA = A; best = pts; }
      });
      return {id: g.id, d, c: best ? centroid(best) : [0, 0]};
    });
  }
  function drawMap(atlas) {
    const svg = $('#map');
    const OFF = {FL:[12,4],LA:[-8,0],KY:[6,2],ID:[0,14],MN:[-6,0],VA:[8,4],WV:[-4,6],NC:[6,0],CA:[-10,0],NY:[6,0],TN:[0,2],HI:[-14,-14],MI:[6,10]};
    let html = '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#F1EDE5"/><line x1="0" y1="0" x2="0" y2="6" stroke="#CFC8BC" stroke-width="2"/></pattern></defs><g>';
    let labels = '<g>';
    for (const f of decodeTopo(atlas, 'states')) {
      const st = FIPS[f.id]; if (!st) continue;
      paths[st] = f.d;
      html += '<path class="st" data-st="' + st + '" d="' + f.d + '"><title>' + NAMES[st] + '</title></path>';
      if (!SMALL.includes(st)) { const o = OFF[st] || [0, 0]; labels += '<text data-lab="' + st + '" x="' + (f.c[0] + o[0]).toFixed(1) + '" y="' + (f.c[1] + o[1]).toFixed(1) + '">' + st + '</text>'; }
    }
    svg.innerHTML = html + '</g>' + labels + '</g><path class="hover-outline" id="hover-outline" d=""></path><path class="sel-outline" id="sel-outline" d=""></path>';
    const tip = $('#tip'), box = $('#map-box'), hov = $('#hover-outline');
    svg.addEventListener('click', e => { const p = e.target.closest('.st'); if (p) selectState(p.dataset.st, true); });
    svg.addEventListener('pointermove', e => {
      const p = e.target.closest('.st');
      if (!p || e.pointerType === 'touch') { tip.classList.remove('on'); hov.setAttribute('d', ''); return; }
      const st = p.dataset.st; hov.setAttribute('d', paths[st]);
      tip.innerHTML = tipHtml(st);
      const r = box.getBoundingClientRect();
      let x = e.clientX - r.left + 14; const y = e.clientY - r.top + 14;
      if (x + 210 > r.width) x = e.clientX - r.left - 210;
      tip.style.left = x + 'px'; tip.style.top = y + 'px'; tip.classList.add('on');
    });
    svg.addEventListener('pointerleave', () => { tip.classList.remove('on'); hov.setAttribute('d', ''); });
  }
  function counts(st) { return (CUR && CUR.bystate && CUR.bystate[st]) || [0, 0, 0, 0]; }
  function binOf(st) {
    if (NONVOTING.has(st)) return 'nv';
    const t = counts(st), k = t[0] + t[1];
    if (!k) return 'none';
    const s = t[0] / k;
    return s === 1 ? 'ya' : s >= 0.6 ? 'ym' : s > 0.4 ? 'sp' : s > 0 ? 'nm' : 'na';
  }
  function tipHtml(st) {
    if (!CUR) return '<b>' + NAMES[st] + '</b>';
    if (NONVOTING.has(st)) return '<b>' + NAMES[st] + '</b><span class="muted">No floor vote in Congress</span>';
    const t = counts(st);
    const parts = [['Yea', t[0]], ['Nay', t[1]], ['Present', t[2]], ['Not voting', t[3]]].filter(p => p[1]).map(p => p[1] + ' ' + p[0]);
    return '<b>' + NAMES[st] + '</b><span class="muted">' + (CUR.ch === 'h' ? 'House members' : 'Senators') + ':</span> ' + (parts.join(' · ') || 'no record');
  }
  function paintMap() {
    const svg = $('#map');
    svg.classList.toggle('loading', !CUR);
    svg.querySelectorAll('.st').forEach(p => p.setAttribute('fill', BIN[binOf(p.dataset.st)].fill));
    svg.querySelectorAll('text').forEach(t => t.setAttribute('fill', BIN[binOf(t.dataset.lab)].ink));
    const so = $('#sel-outline'); if (so) so.setAttribute('d', (S.state && paths[S.state]) || '');
    renderChips(); renderLegend(); renderMapTable();
  }
  function renderChips() {
    $('#chips').innerHTML = SMALL.concat(TERR).map(st => { const b = BIN[binOf(st)];
      return '<button type="button" class="chip-st" data-st="' + st + '" aria-pressed="' + (S.state === st) + '" style="--f:' + (b.chip || b.fill) + ';--i:' + b.ink + '" title="' + NAMES[st] + '">' + st + '</button>'; }).join('');
  }
  function renderLegend() {
    $('#legend').innerHTML = ['ya','ym','sp','nm','na','none','nv'].map(k => '<span><span class="sw" style="background:' +
      (k === 'none' ? 'repeating-linear-gradient(45deg,#F1EDE5 0 3px,#CFC8BC 3px 5px)' : BIN[k].fill) + '"></span>' + BIN[k].label + '</span>').join('');
  }
  function renderMapTable() {
    if (!CUR) { $('#map-table').innerHTML = ''; return; }
    const sts = Object.keys(NAMES).filter(st => !(CUR.ch === 's' && NONVOTING.has(st))).sort((a, b) => NAMES[a].localeCompare(NAMES[b]));
    $('#map-table').innerHTML = '<table><thead><tr><th scope="col">State</th><th scope="col">Yea</th><th scope="col">Nay</th><th scope="col">Present</th><th scope="col">Not voting</th></tr></thead><tbody>' +
      sts.map(st => NONVOTING.has(st) ? '<tr><td>' + NAMES[st] + '</td><td colspan="4">No floor vote</td></tr>'
        : '<tr><td>' + NAMES[st] + '</td>' + counts(st).map(n => '<td>' + n + '</td>').join('') + '</tr>').join('') + '</tbody></table>';
  }
  function tallyBar(m) {
    const parts = [['Yea', m.tot[0], '#01665E'], ['Nay', m.tot[1], '#8C510A'], ['Present', m.tot[2], '#C9A96E'], ['Not voting', m.tot[3], '#CFC8BC']].filter(p => p[1] > 0);
    const total = parts.reduce((a, p) => a + p[1], 0) || 1;
    return '<div class="tally" role="img" aria-label="' + parts.map(p => p[0] + ' ' + p[1]).join(', ') + '">' + parts.map(p => '<span style="flex:' + p[1] / total + ';background:' + p[2] + '"></span>').join('') + '</div>' +
      '<div class="tally-legend">' + parts.map(p => '<span><i style="background:' + p[2] + '"></i>' + p[0] + ' <b>' + fmt(p[1]) + '</b></span>').join('') + '</div>';
  }
  function partyTable(v) {
    const rows = Object.entries(v.party || {}).filter(([, t]) => t.Y + t.N + t.P + t.X > 0).sort((a, b) => a[0].localeCompare(b[0]));
    return '<table class="parties"><caption class="visually-hidden">Votes by party</caption><thead><tr><th scope="col">Party</th><th scope="col">Yea</th><th scope="col">Nay</th><th scope="col">Present</th><th scope="col">Not voting</th></tr></thead><tbody>' +
      rows.map(([p, t]) => '<tr><td>' + (PARTY[p] ? PARTY[p] + 's' : esc(p)) + '</td><td>' + t.Y + '</td><td>' + t.N + '</td><td>' + t.P + '</td><td>' + t.X + '</td></tr>').join('') + '</tbody></table>';
  }
  function renderMapShows() {
    const m = BYID[S.vote];
    if (!m) { $('#map-shows').innerHTML = '<p>No vote selected.</p>'; return; }
    const mn = majorityNote(m);
    $('#map-shows').innerHTML = '<div class="shows-top"><div class="kicker">Map shows · ' + CHN[m.ch] + ' roll call ' + m.roll + ' · ' + apDate(m.date) + '</div>' +
      '<button type="button" class="linkish" data-jump>Pick another vote ↓</button></div>' +
      '<h2>' + esc(label(m)) + '</h2>' +
      '<p>' + esc(m.q) + ' · <b>' + resultLine(m) + '</b>' + (mn ? ' · ' + mn : '') + ' · <a href="' + esc(safeUrl(m.src)) + '" target="_blank" rel="noopener">Official record ↗</a></p>' +
      (CUR && CUR.id === m.id ? '<details class="table-view"><summary>Totals by party</summary>' + tallyBar(m) + partyTable(CUR) + '</details>' : '');
  }

  // ---------------------------------------------------------------- state panel
  function title(m) { if (m.ch === 's') return 'Sen.'; if (m.st === 'PR') return 'Res. Comm.'; if (NONVOTING.has(m.st)) return 'Del.'; return 'Rep.'; }
  function seatLabel(m) {
    if (m.ch === 's') return m.rank ? m.rank.charAt(0).toUpperCase() + m.rank.slice(1) + ' senator' : 'Senator';
    if (m.st === 'PR') return 'Resident commissioner';
    if (NONVOTING.has(m.st)) return 'Delegate';
    return m.d === 0 ? 'At-large district' : 'District ' + m.d;
  }
  function initials(name) { const p = name.replace(/,.*$/, '').split(/\s+/); return (p[0][0] + p[p.length - 1][0]).toUpperCase(); }
  function termEnd(m) { if (!m.end) return ''; const [y, mo] = m.end.split('-').map(Number); return ' · Term ends ' + MON[mo - 1] + ' ' + y; }
  function memberCard(m, hist) {
    const code = CUR && CUR.ch === m.ch ? (CUR.pos[m.id] || 'O') : null;
    const open = S.open.has(m.id);
    const img = m.photo ? '<img class="ph" loading="lazy" src="data/photos/' + m.id + '.jpg" alt="" width="52" height="64">' : '<div class="initials" aria-hidden="true">' + initials(m.name) + '</div>';
    let h = '<article class="member">' + img +
      '<div><div class="m-name">' + title(m) + ' ' + esc(m.name) + '</div>' +
      '<div class="m-meta">' + (PARTY[m.party] || esc(m.party)) + ' · ' + seatLabel(m) + termEnd(m) + '</div></div>' +
      '<div>' + (code ? badge(code) : '') + '</div>';
    if (NONVOTING.has(m.st)) {
      return h + '<p class="note" style="grid-column:2 / 4;margin:0">Delegates may not vote on final passage of bills in the full House, so they do not appear in these roll call records.</p></article>';
    }
    h += '<div class="m-actions"><button type="button" class="linkish" data-toggle="' + m.id + '" aria-expanded="' + open + '">' + (open ? 'Hide recent votes' : 'Recent votes') + '</button>' +
      (m.url ? '<a class="linkish" href="' + esc(safeUrl(m.url)) + '" target="_blank" rel="noopener">Official website ↗</a>' : '') + '</div>';
    if (open) {
      if (!hist) h += '<p class="note" style="grid-column:1 / 4">Loading…</p>';
      else {
        const rows = (hist.members[m.id] || []).filter(([id]) => hist.votes[id]);
        h += rows.length ? '<ul class="history">' + rows.map(([id, c]) => { const v = hist.votes[id];
          return '<li><button type="button" data-vote="' + id + '"><span class="d">' + apDate(v.date, false) + ' · </span>' + esc(label(v)) + '</button>' + badge(c, true) + '</li>'; }).join('') + '</ul>'
          : '<p class="note" style="grid-column:1 / 4">No recorded votes yet.</p>';
      }
    }
    return h + '</article>';
  }
  function renderState() {
    const panel = $('#state-panel');
    const st = S.state;
    if (!st) {
      panel.innerHTML = '<div class="kicker">Your state</div><h2>Pick a state</h2><p class="prompt">Click a state on the map, tap a button under it, or choose from the list to see its senators and House members and how each one voted.</p>';
      return;
    }
    const hist = stateData.get(st) || null;
    const sen = membersOf(st, 's').sort((a, b) => (a.rank === 'senior' ? -1 : b.rank === 'senior' ? 1 : 0));
    const house = membersOf(st, 'h').sort((a, b) => a.d - b.d);
    const m = BYID[S.vote];
    let h = '<div class="kicker">State</div><h2>' + NAMES[st] + '</h2>';
    if (NONVOTING.has(st)) {
      h += '<p class="state-sub">' + (st === 'PR' ? 'Represented in the House by a resident commissioner' : 'Represented in the House by a delegate') + '. No senators.</p>';
    } else {
      h += '<p class="state-sub">2 senators · ' + SEATS[st] + ' House seat' + (SEATS[st] > 1 ? 's' : '') + '</p>';
      if (OPEN_STATES[st]) h += '<a class="st-link" href="' + esc(OPEN_STATES[st]) + '">Closer to home: ' + NAMES[st] + '’s state legislature ›</a>';
      if (m && CUR && CUR.id === m.id) {
        const t = counts(st);
        const notIn = membersOf(st, m.ch).filter(x => !CUR.pos[x.id]).length;
        const parts = [['Yea', t[0]], ['Nay', t[1]], ['Present', t[2]], ['Not voting', t[3]], ['Not in office then', notIn]].filter(p => p[1]).map(p => '<b>' + p[1] + '</b> ' + p[0]);
        h += '<p class="del-summary">On ' + CHN[m.ch] + ' roll call ' + m.roll + (m.legis ? ' (' + esc(m.legis) + ')' : '') + ', ' + NAMES[st] + '’s ' + (m.ch === 'h' ? 'House members' : 'senators') + ': ' + (parts.join(' · ') || 'no record') + '</p>';
      }
    }
    if (sen.length) {
      h += '<div class="chamber-head"><h3>Senate</h3><span>' + sen.length + ' senators</span></div>';
      if (m && m.ch !== 's') h += '<p class="note">The vote on the map is a House vote. Open “Recent votes” to see Senate votes.</p>';
      h += sen.map(x => memberCard(x, hist)).join('');
    }
    h += '<div class="chamber-head"><h3>House of Representatives</h3><span>' + house.length + (NONVOTING.has(st) ? '' : ' of ' + SEATS[st]) + '</span></div>';
    if (m && m.ch !== 'h' && !NONVOTING.has(st)) h += '<p class="note">The vote on the map is a Senate vote. Open “Recent votes” to see House votes.</p>';
    h += house.map(x => memberCard(x, hist)).join('');
    if (!NONVOTING.has(st)) {
      const have = new Set(house.map(x => x.d));
      const want = SEATS[st] === 1 ? [0] : Array.from({length: SEATS[st]}, (_, i) => i + 1);
      want.filter(d => !have.has(d)).forEach(d => { h += '<div class="vacant"><b>' + (d === 0 ? 'At-large seat' : 'District ' + d) + ':</b> vacant</div>'; });
    }
    panel.innerHTML = h;
  }

  // ---------------------------------------------------------------- vote list
  function inTopic(m, k) { return k === 'all' || (k === 'hl' ? !!m.hl : (m.topics || []).includes(k)); }
  function matchesSearch(m) {
    if (!S.q) return true;
    const words = S.q.toLowerCase().replace(/[.\s]+/g, ' ').trim().split(' ');
    const hay = (label(m) + ' ' + m.legis + ' ' + m.q + ' ' + m.title + ' ' + (m.amdtText || '')).toLowerCase().replace(/[.\s]+/g, ' ');
    const compact = hay.replace(/ /g, '');
    return words.every(w => hay.includes(w)) || compact.includes(S.q.toLowerCase().replace(/[.\s]+/g, ''));
  }
  function filtered() { return INDEX.filter(m => (S.chamber === 'all' || m.ch === S.chamber) && inTopic(m, S.topic) && matchesSearch(m)); }
  function renderTopics() {
    const opts = [['all', 'All topics'], ['hl', '★ Editor’s highlights']].concat(TOPICS.map(t => [t.id, t.name]));
    $('#topics').innerHTML = opts.map(([k, n]) => '<button type="button" class="tchip" data-topic="' + k + '" aria-pressed="' + (S.topic === k) + '">' + esc(n) +
      ' <span>' + INDEX.filter(m => inTopic(m, k)).length + '</span></button>').join('');
  }
  function renderVotes() {
    const list = filtered();
    const shown = list.slice(0, S.shown);
    $('#vote-list').innerHTML = (shown.length ? '' : '<li class="empty">No votes match these filters' + (S.all ? '.' : ' in recent votes. Try “Load older votes” below.') + '</li>') + shown.map(m => {
      const sel = m.id === S.vote;
      return '<li class="vote-row' + (sel ? ' is-selected' : '') + '">' +
        '<button type="button" class="vote-btn" data-vote="' + m.id + '" aria-pressed="' + sel + '">' +
        '<div class="v-top"><span class="chamber ' + m.ch + '">' + CHN[m.ch] + '</span><span>Roll call ' + m.roll + ' · ' + apDate(m.date) + '</span>' +
        (m.hl ? '<span class="star">★ Highlight</span>' : '') + (m.topics || []).map(k => TOPIC_NAME[k] ? '<span class="tag">' + esc(TOPIC_NAME[k]) + '</span>' : '').join('') +
        (sel ? '<span class="onmap">● On the map</span>' : '') + '</div>' +
        '<div class="v-title">' + esc(label(m)) + '</div><div class="v-q">' + esc(m.q) + '</div></button>' +
        '<div class="v-foot"><span><b style="color:var(--ink)">' + esc(m.result) + '</b> · Yea ' + fmt(m.tot[0]) + ' · Nay ' + fmt(m.tot[1]) + (m.tot[2] ? ' · Present ' + m.tot[2] : '') + ' · Not voting ' + m.tot[3] + '</span>' +
        '<a href="' + esc(safeUrl(m.src)) + '" target="_blank" rel="noopener">Official record ↗</a></div></li>';
    }).join('');
    let more = '';
    if (list.length > S.shown) more += '<button type="button" class="btn btn-ghost" data-more-votes>Show more (' + fmt(list.length - S.shown) + ' left)</button>';
    if (!S.all) more += '<button type="button" class="linkish" data-load-all>Load older votes</button>';
    $('#list-more').innerHTML = more;
    $('#list-more').hidden = !more;
  }
  async function loadAll() {
    if (S.all) return;
    const btn = document.querySelector('[data-load-all]'); if (btn) btn.textContent = 'Loading…';
    try {
      const all = await getJSON('data/votes-all.json');
      const hl = {}; INDEX.forEach(m => { if (m.hl) hl[m.id] = m.hl; });
      INDEX = all.map(m => (hl[m.id] ? Object.assign(m, {hl: hl[m.id]}) : m));
      INDEX.forEach(m => { BYID[m.id] = BYID[m.id] || m; });
      S.all = true;
    } catch (e) { if (btn) btn.textContent = 'Could not load older votes. Try again'; return; }
    renderTopics(); renderVotes();
  }

  // ---------------------------------------------------------------- selection
  function fillSelect() {
    $('#state-select').innerHTML = '<option value="">Choose a state…</option>' +
      Object.keys(NAMES).sort((a, b) => NAMES[a].localeCompare(NAMES[b])).map(st => '<option value="' + st + '">' + NAMES[st] + '</option>').join('');
    $('#state-select').value = S.state || '';
  }
  async function selectState(st, scroll) {
    if (!NAMES[st]) return;
    S.state = st; S.open.clear(); storeSet('rp-state', st);
    $('#state-select').value = st;
    const so = $('#sel-outline'); if (so) so.setAttribute('d', paths[st] || '');
    renderChips(); renderState(); syncHash();
    if (scroll && window.innerWidth < 960) $('#state-panel').scrollIntoView({behavior: 'smooth', block: 'start'});
    try { stateData.set(st, await loadState(st)); if (S.state === st) renderState(); } catch (e) { /* history is optional */ }
  }
  async function selectVote(id) {
    if (!BYID[id]) return;
    S.vote = id;
    renderMapShows(); renderVotes(); renderHighlights(); syncHash();
    try {
      const v = await loadVote(id);
      if (S.vote !== id) return;
      CUR = v;
    } catch (e) {
      if (S.vote === id) $('#map-shows').insertAdjacentHTML('beforeend', '<p class="notice">This vote’s details could not be loaded. Please try again.</p>');
      return;
    }
    paintMap(); renderMapShows(); renderState();
  }
  function smooth() { return matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'; }
  function showMap() {
    const r = $('#map-box').getBoundingClientRect();
    if (r.top >= 0 && r.bottom <= window.innerHeight) return;   // already fully on screen
    $('#map-card').scrollIntoView({behavior: smooth(), block: 'start'});
  }
  function syncHash() { history.replaceState(null, '', '#' + (S.state || '') + '/' + (S.vote || '')); }
  function readHash() { const [st, id] = decodeURIComponent(location.hash.slice(1)).split('/'); return {st: NAMES[st] ? st : null, id: id || null}; }

  // ---------------------------------------------------------------- events
  document.addEventListener('click', e => {
    const t = e.target;
    const vb = t.closest('[data-vote]');
    // Picking a vote anywhere but the state panel brings the map into view, so readers see it change.
    if (vb) { selectVote(vb.dataset.vote); if (!vb.closest('#state-panel')) showMap(); return; }
    if (t.closest('[data-jump]')) {
      const row = document.querySelector('.vote-row.is-selected');
      (row || $('#votes-card')).scrollIntoView({behavior: smooth(), block: row ? 'center' : 'start'});
      return;
    }
    const tg = t.closest('[data-toggle]');
    if (tg) { const id = tg.dataset.toggle; S.open.has(id) ? S.open.delete(id) : S.open.add(id); renderState(); const b = document.querySelector('[data-toggle="' + id + '"]'); if (b) b.focus(); return; }
    const ch = t.closest('.chip-st');
    if (ch) { selectState(ch.dataset.st, true); return; }
    const cb = t.closest('[data-chamber]');
    if (cb) { S.chamber = cb.dataset.chamber; S.shown = PAGE; document.querySelectorAll('[data-chamber]').forEach(b => b.setAttribute('aria-pressed', b === cb)); renderVotes(); return; }
    const tb = t.closest('[data-topic]');
    if (tb) { S.topic = tb.dataset.topic; S.shown = PAGE; renderTopics(); renderVotes(); return; }
    const mb = t.closest('[data-more]');
    if (mb) { const ol = mb.previousElementSibling; ol.classList.toggle('open'); mb.textContent = ol.classList.contains('open') ? 'Show fewer' : 'Show all ' + ol.children.length + ' votes'; return; }
    if (t.closest('[data-more-votes]')) { S.shown += PAGE; renderVotes(); return; }
    if (t.closest('[data-load-all]')) { loadAll(); }
  });
  $('#state-select').addEventListener('change', e => { if (e.target.value) selectState(e.target.value, true); });
  let searchTimer;
  $('#vote-search').addEventListener('input', e => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { S.q = e.target.value.trim(); S.shown = PAGE; renderVotes(); if (S.q && !S.all) loadAll(); }, 200); });

  // ---------------------------------------------------------------- start
  async function init() {
    let atlas;
    try {
      [META, MEMBERS, TOPICS, HL, INDEX, atlas] = await Promise.all(['data/meta.json', 'data/members.json', 'data/topics.json',
        'data/highlights.json', 'data/votes-recent.json', 'assets/us-states.json'].map(getJSON));
    } catch (e) {
      $('#notice').innerHTML = '<p class="notice">The vote data could not be loaded right now. Please refresh the page in a minute.</p>';
      $('#map-shows').innerHTML = '';
      return;
    }
    TOPICS.forEach(t => { TOPIC_NAME[t.id] = t.name; });
    HL.editor.concat(HL.watch).forEach(c => { HL_BY_ID[c.id] = c; });
    INDEX.forEach(m => { BYID[m.id] = m; });
    const updated = [];
    if (META.latest_vote) updated.push('Latest vote ' + apDate(META.latest_vote));
    if (META.last_checked) {
      // show the check date in Eastern time, where Congress meets
      const et = new Date(META.last_checked).toLocaleDateString('en-CA', {timeZone: 'America/New_York'});
      updated.push('Checked ' + apDate(et));
    }
    $('#updated').textContent = 'Official records from Congress.gov and Senate.gov · Updated daily' + (updated.length ? ' · ' + updated.join(' · ') : '');

    const hash = readHash();
    S.state = hash.st || (NAMES[storeGet('rp-state')] ? storeGet('rp-state') : null);
    if (hash.id && !BYID[hash.id]) await loadAll();
    const firstCard = HL.editor.concat(HL.watch).find(c => c.steps.some(id => BYID[id]));
    S.vote = (hash.id && BYID[hash.id]) ? hash.id : firstCard ? newestId(firstCard.steps.filter(id => BYID[id])) : (INDEX[0] && INDEX[0].id);

    fillSelect(); renderHighlights(); renderTopics(); renderVotes(); renderLegend(); renderState();
    drawMap(atlas); paintMap();
    // States open on the state legislatures pages get a link in the state panel (optional).
    getJSON('states/data/states.json').then(d => {
      (d.states || []).forEach(r => { if (r.status === 'open' && /^\/states\/[a-z-]+\/$/.test(r.url)) OPEN_STATES[r.st] = r.url; });
      renderState();
    }).catch(() => {});
    if (S.vote) selectVote(S.vote);
    if (S.state) selectState(S.state, false);
  }
  init();
})();

/* Res Plebis · Closer to Home: one state legislature's page (the same script serves every state).
   Loads the JSON files built each morning (data/…) and draws the highlights, district map,
   lawmaker panel and vote list. No tracking. Address lookups go from the reader's browser
   straight to the Census Bureau (or the state's own map service); Res Plebis never sees them. */
(function () {
  'use strict';

  // ---------------------------------------------------------------- constants
  const ST = document.body.dataset.state;
  const MON = ['Jan.','Feb.','March','April','May','June','July','Aug.','Sept.','Oct.','Nov.','Dec.'];
  // Diverging Yea/Nay scale shared with the Congress map (teal / brown, never party colors).
  const BIN = {
    ya:  {label:'All Yea',     fill:'#01665E', ink:'#FFFFFF'},
    ym:  {label:'Mostly Yea',  fill:'#4AA59C', ink:'#0E1E1C'},
    sp:  {label:'Divided',     fill:'#ECEAE6', ink:'#2A2420'},
    nm:  {label:'Mostly Nay',  fill:'#CC9A45', ink:'#2B2210'},
    na:  {label:'All Nay',     fill:'#8C510A', ink:'#FFFFFF'},
    none:{label:'No Yea or Nay votes', fill:'url(#hatch)', ink:'#5D554E'},
    idle:{label:'', fill:'#E6E0D4', ink:'#5D554E'}
  };
  const WORD = {Y:'Yea', N:'Nay', X:'Not voting', E:'Excused from voting', A:'Excused (absent)', O:'Not in office'};
  const PARTY = {D:'Democrat', R:'Republican', I:'Independent', U:'Unaffiliated', G:'Green', L:'Libertarian'};
  const PAGE = 40;

  // ---------------------------------------------------------------- state
  const S = {vote: null, dist: null, you: null, ch: 'all', topic: 'all', q: '', shown: PAGE, zoom: 0, open: new Set()};
  let CFG = {}, CUR_MEM = [], ALL = [], BY_MID = {}, TOPICS = [], TOPIC_NAME = {}, HL = {editor: [], watch: []}, HL_BY_ID = {};
  let INDEX = [], BYID = {}, CUR = null, GEO = null, SUBS = [], ZOOMS = [];
  const voteCache = new Map(), histCache = new Map(), histData = new Map();
  const TODAY = new Date().toLocaleDateString('en-CA', {timeZone: 'America/New_York'});

  // ---------------------------------------------------------------- helpers
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt = n => Number(n || 0).toLocaleString('en-US');
  function apDate(iso, year = true) { if (!iso) return ''; const [y, m, d] = iso.slice(0, 10).split('-').map(Number); return MON[m - 1] + ' ' + d + (year ? ', ' + y : ''); }
  const safeUrl = u => (/^https:\/\/[a-z0-9.-]+\.(gov|org|com|us)\//i.test(u || '') ? u : '#');
  function getJSON(path) { return fetch(path, {cache: 'no-cache'}).then(r => { if (!r.ok) throw new Error(path + ' ' + r.status); return r.json(); }); }
  function once(map, key, path) { if (!map.has(key)) map.set(key, getJSON(path).catch(e => { map.delete(key); throw e; })); return map.get(key); }
  const num = sd => String(sd || '').replace(/[A-C]$/, '');
  const chName = ch => CFG.chambers[ch].name;
  const newestId = ids => ids.slice().sort((a, b) => (BYID[b].date.localeCompare(BYID[a].date)) || (BYID[b].seq - BYID[a].seq))[0];
  // Organizing votes arrive in capitals ("ELECTION OF THE PRESIDENT OF THE SENATE"); show them in sentence case.
  function sentence(s) {
    s = (s || '').trim();
    return s.replace(/^[A-Z][A-Z ,.'-]+?(?=\s+[A-Z][a-z]|$)/, m => (m.charAt(0) + m.slice(1).toLowerCase())
      .replace(/\b(senate|house|president|speaker|pro tem|rules?)\b/g, w => w.replace(/\b\w/g, c => c.toUpperCase())));
  }
  function initials(name) { const p = name.replace(/\(.*?\)/g, '').trim().split(/\s+/); return (p[0][0] + p[p.length - 1][0]).toUpperCase(); }

  // ---------------------------------------------------------------- vote labels
  function amd(q) { const m = (q || '').match(/^FLA\s+(.*?)\s*\/(\d+\/\d+)/); return m ? 'Floor Amendment ' + m[2] + ' (' + m[1] + ')' : q; }
  function stepLabel(v) {
    if (v.act) return v.res ? v.act.replace(new RegExp('\\s*' + v.res + '\\s*$'), '') : v.act;
    return v.bill ? amd(v.q).replace(/^On /, '') : sentence(v.q);
  }
  function label(v) {
    const h = v.hl && HL_BY_ID[v.hl];
    if (h) return (h.short || h.headline) + ' (' + v.bill + '): ' + stepLabel(v);
    return v.bill ? v.bill + ': ' + v.title : sentence(v.q);
  }
  const resultLine = v => (v.res ? esc(v.res) + ' ' : '') + fmt(v.tot[0]) + '–' + fmt(v.tot[1]);
  function badge(code, small) { return '<span class="badge ' + (WORD[code] ? code : 'other') + (small ? ' sm' : '') + '">' + (code === 'Y' ? '✓ ' : code === 'N' ? '✕ ' : '') + esc(WORD[code] || code) + '</span>'; }

  // ---------------------------------------------------------------- highlights & watchlist
  function stepsHtml(card) {
    const steps = card.steps.filter(id => BYID[id]);
    const chambers = ['h', 's'].filter(ch => steps.some(id => BYID[id].ch === ch))
      .sort((a, b) => steps.filter(i => BYID[i].ch === a).map(i => BYID[i].date).sort()[0].localeCompare(steps.filter(i => BYID[i].ch === b).map(i => BYID[i].date).sort()[0]));
    let h = '';
    for (const ch of chambers) {
      const list = steps.filter(id => BYID[id].ch === ch), long = list.length > 3;
      h += '<div class="ch-label">' + esc(chName(ch)) + '</div><ol class="steps' + (long ? ' long' : '') + '">' + list.map(id => {
        const v = BYID[id];
        return '<li class="' + (id === S.vote ? 'on' : '') + '"><span class="d">' + apDate(v.date, false) + '</span>' +
          '<button type="button" class="step" data-vote="' + id + '" title="Show on the map">' + esc(stepLabel(v)) + '</button>' +
          '<span class="res"><b>' + esc(v.res || '') + '</b> ' + v.tot[0] + '–' + v.tot[1] + '</span></li>';
      }).join('') + '</ol>' + (long ? '<button type="button" class="linkish more-steps" data-more>Show all ' + list.length + ' votes</button>' : '');
    }
    if (card.waiting) h += '<div class="ch-label">' + esc(chName(card.waiting)) + '</div><p class="pending">No floor vote yet. Votes in the ' + esc(chName(card.waiting)) + ' will appear here automatically the morning after they happen.</p>';
    return h;
  }
  function statusLine(c) {
    if (c.chapter) return '<p class="hl-law">Enacted: ' + esc(c.chapter.replace(/^CH0*/, 'Chapter ')) + '</p>';
    return c.status ? '<p class="hl-note">Latest official status: ' + esc(c.status) + '</p>' : '';
  }
  function renderHighlights() {
    $('#highlights-section').hidden = !HL.editor.length;
    $('#watch-section').hidden = !HL.watch.length;
    $('.layout').classList.toggle('no-watch', !HL.watch.length);
    $('#highlights').innerHTML = HL.editor.map((c, i) => {
      const steps = c.steps.filter(id => BYID[id]), last = steps.length ? BYID[newestId(steps)] : null;
      const topic = c.topic && TOPIC_NAME[c.topic] ? ' · ' + esc(TOPIC_NAME[c.topic]) : '';
      return '<article class="card hl-card editor' + (i === 0 ? ' hl-lead' : '') + '"><div>' +
        '<div class="kicker">★ Editor’s highlight' + topic + '</div><h3 class="hl-title">' + esc(c.headline) + '</h3>' +
        (c.summary ? '<p class="summary"><span class="summary-label">Res Plebis summary</span>' + esc(c.summary) + '</p>' : '') +
        (c.note ? '<p class="hl-note">' + esc(c.note) + '</p>' : '') + statusLine(c) +
        (last ? '<div class="btn-row"><button type="button" class="btn btn-primary" data-vote="' + last.id + '">Show the latest vote on the map</button>' +
          (c.url ? '<a class="btn btn-ghost" href="' + esc(safeUrl(c.url)) + '" target="_blank" rel="noopener">Bill page ↗</a>' : '') + '</div>'
          : '<p class="pending">No floor votes on this bill yet. They will appear here automatically.</p>') +
        '</div><div>' + stepsHtml(c) + '</div></article>';
    }).join('');
    $('#watchlist').innerHTML = HL.watch.map(c => {
      const steps = c.steps.filter(id => BYID[id]), last = steps.length ? BYID[newestId(steps)] : null;
      return '<article class="watch-item"><div class="kicker">' + esc(TOPIC_NAME[c.topic] || 'Watchlist') + '</div>' +
        '<h3 class="hl-title sm">' + esc(c.bill + ': ' + c.title) + '</h3>' + stepsHtml(c) + statusLine(c) +
        (last ? '<div class="btn-row"><button type="button" class="btn btn-ghost btn-sm" data-vote="' + last.id + '">Show the latest vote on the map</button></div>' : '') + '</article>';
    }).join('');
  }

  // ---------------------------------------------------------------- map
  // District of each voter on the day of the vote (members can change seats), from the vote record.
  const dOf = id => (CUR && CUR.d && CUR.d[id]) || (BY_MID[id] && BY_MID[id].d) || '';
  const nameOf = id => (BY_MID[id] && BY_MID[id].name) || id;
  function unitVoters(sd) {
    if (!CUR) return [];
    return Object.keys(CUR.pos).filter(id => CUR.ch === 'h' ? dOf(id) === sd : num(dOf(id)) === num(sd));
  }
  function counts(sd) {
    const t = [0, 0, 0];
    unitVoters(sd).forEach(id => { const c = CUR.pos[id]; if (c === 'Y') t[0]++; else if (c === 'N') t[1]++; else t[2]++; });
    return t;
  }
  function binOf(sd) {
    if (!CUR) return 'idle';
    const t = counts(sd), k = t[0] + t[1];
    if (!k) return 'none';
    const s = t[0] / k;
    return s === 1 ? 'ya' : s >= 0.6 ? 'ym' : s > 0.4 ? 'sp' : s > 0 ? 'nm' : 'na';
  }
  function drawMap() {
    const svg = $('#map');
    svg.setAttribute('viewBox', '0 0 ' + GEO.w + ' ' + GEO.h);
    let h = '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#F1EDE5"/><line x1="0" y1="0" x2="0" y2="6" stroke="#CFC8BC" stroke-width="2"/></pattern></defs>';
    // Thick white lines underneath, fills on top, then thin lines: district borders read heavier than subdistrict borders.
    h += '<g>' + SUBS.map(sd => '<path class="under" data-sd="' + sd + '" d="' + GEO.d[sd] + '" stroke="#fff" stroke-width="2.6" stroke-linejoin="round"/>').join('') + '</g>';
    h += '<g>' + SUBS.map(sd => '<path class="ld" data-sd="' + sd + '" d="' + GEO.d[sd] + '"><title>District ' + sd + '</title></path>').join('') + '</g>';
    h += '<g pointer-events="none">' + SUBS.map(sd => '<path d="' + GEO.d[sd] + '" fill="none" stroke="rgba(255,255,255,.85)" stroke-width=".6"/>').join('') + '</g>';
    h += '<g id="g-sel"></g><g id="g-lbl"></g>';
    svg.innerHTML = h;
    const lbl = [];
    svg.querySelectorAll('path.ld').forEach(p => { const b = p.getBBox(); lbl.push('<text class="lbl" data-sd="' + p.dataset.sd + '" data-a="' + (b.width * b.height).toFixed(0) + '" x="' + (b.x + b.width / 2).toFixed(1) + '" y="' + (b.y + b.height / 2).toFixed(1) + '">' + p.dataset.sd + '</text>'); });
    $('#g-lbl').innerHTML = lbl.join('');
    svg.classList.remove('loading');
    const tip = $('#tip'), box = $('#map-box');
    svg.addEventListener('pointermove', e => {
      const p = e.target.closest('path.ld');
      if (!p || e.pointerType === 'touch') { tip.classList.remove('on'); return; }
      tip.innerHTML = tipHtml(p.dataset.sd);
      const r = box.getBoundingClientRect(); let x = e.clientX - r.left + 14; if (x + 230 > r.width) x = e.clientX - r.left - 230;
      tip.style.left = x + 'px'; tip.style.top = (e.clientY - r.top + 14) + 'px'; tip.classList.add('on');
    });
    svg.addEventListener('pointerleave', () => tip.classList.remove('on'));
    svg.addEventListener('click', e => { const p = e.target.closest('path.ld'); if (p) selectDistrict(num(p.dataset.sd), null, true); });
  }
  function tipHtml(sd) {
    const label = '<b>District ' + esc(CUR && CUR.ch === 's' ? num(sd) : sd) + '</b>';
    if (!CUR) {
      const ms = CUR_MEM.filter(m => m.ch === 'h' ? m.d === sd : num(m.d) === num(sd));
      return label + ms.map(m => esc(m.name) + ' (' + esc(m.party) + ')').join('<br>');
    }
    const ids = unitVoters(sd);
    return label + (ids.length ? ids.map(id => esc(nameOf(id)) + (BY_MID[id] ? ' (' + esc(BY_MID[id].party) + ')' : '') + ': ' + WORD[CUR.pos[id]]).join('<br>') : '<span class="muted">No record</span>');
  }
  function paintMap() {
    const svg = $('#map'); if (!GEO) return;
    const bins = {}; SUBS.forEach(sd => { bins[sd] = BIN[binOf(sd)]; });
    svg.querySelectorAll('path.under, path.ld').forEach(p => p.setAttribute('fill', bins[p.dataset.sd].fill));
    const vb = svg.viewBox.baseVal, upp = vb.width / (svg.getBoundingClientRect().width || 600);
    svg.style.setProperty('--lf', (10 * upp).toFixed(2) + 'px');
    svg.querySelectorAll('.lbl').forEach(t => { t.setAttribute('fill', bins[t.dataset.sd].ink); t.style.display = (+t.dataset.a / (upp * upp) > 700) ? '' : 'none'; });
    $('#g-sel').innerHTML = (S.dist ? SUBS.filter(sd => num(sd) === S.dist).map(sd => '<path class="sel" stroke-width="' + (2.6 * upp).toFixed(2) + '" d="' + GEO.d[sd] + '"/>').join('') : '') +
      (S.you && GEO.d[S.you] ? '<path class="you" stroke-width="' + (1.8 * upp).toFixed(2) + '" d="' + GEO.d[S.you] + '"/>' : '');
    $('#legend').innerHTML = CUR ? ['ya','ym','sp','nm','na','none'].map(k => '<span><span class="sw" style="background:' + (k === 'none' ? 'repeating-linear-gradient(45deg,#F1EDE5 0 3px,#CFC8BC 3px 5px)' : BIN[k].fill) + '"></span>' + BIN[k].label + '</span>').join('') : '';
    $('#legend-note').textContent = CUR ? (CUR.ch === 'h' ? 'Each district or subdistrict is shaded by how its ' + CFG.chambers.h.member.toLowerCase() + 's voted.' : 'Each district is shaded by its senator’s vote.') + ' Only Yea and Nay votes count toward the shading.' : '';
    renderMapTable();
  }
  function setZoom(i) {
    S.zoom = i;
    const svg = $('#map'), list = ZOOMS[i][1];
    if (!list) svg.setAttribute('viewBox', '0 0 ' + GEO.w + ' ' + GEO.h);
    else {
      let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
      svg.querySelectorAll('path.ld').forEach(p => { if (!list.includes(p.dataset.sd)) return; const b = p.getBBox(); x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y); x1 = Math.max(x1, b.x + b.width); y1 = Math.max(y1, b.y + b.height); });
      let w = x1 - x0, h = y1 - y0; const ar = GEO.w / GEO.h;
      if (w / h < ar) { const nw = h * ar; x0 -= (nw - w) / 2; w = nw; } else { const nh = w / ar; y0 -= (nh - h) / 2; h = nh; }
      svg.setAttribute('viewBox', [x0 - w * .04, y0 - h * .04, w * 1.08, h * 1.08].map(n => n.toFixed(1)).join(' '));
    }
    $('#zoom').innerHTML = ZOOMS.map((z, k) => '<button type="button" data-z="' + k + '" aria-pressed="' + (k === i) + '">' + esc(z[0]) + '</button>').join('');
    paintMap();
  }
  function zoomFor(sd) { const k = ZOOMS.findIndex((z, j) => j && z[1].includes(sd)); return k > 0 ? k : 0; }
  function renderMapTable() {
    if (!CUR) { $('#map-table').innerHTML = '<p class="note">Pick a vote to see totals by district.</p>'; return; }
    const units = CUR.ch === 'h' ? SUBS : [...new Set(SUBS.map(num))];
    $('#map-table').innerHTML = '<table><thead><tr><th scope="col">District</th><th scope="col">Yea</th><th scope="col">Nay</th><th scope="col">Other</th></tr></thead><tbody>' +
      units.map(u => { const t = counts(u); return '<tr><td>' + u + '</td><td>' + t[0] + '</td><td>' + t[1] + '</td><td>' + t[2] + '</td></tr>'; }).join('') + '</tbody></table>';
  }
  function renderMapShows() {
    const v = BYID[S.vote];
    if (!v) {
      $('#map-shows').innerHTML = '<div class="kicker">District map</div><h2>' + (INDEX.length ? 'Pick a vote to shade the map' : 'Floor votes appear here once the session is under way') + '</h2><p>Click a district to see its lawmakers.</p>';
      return;
    }
    $('#map-shows').innerHTML = '<div class="shows-top"><div class="kicker">Map shows · ' + esc(chName(v.ch)) + ' · ' + apDate(v.date) + '</div>' +
      '<button type="button" class="linkish" data-jump>Pick another vote ↓</button></div><h2>' + esc(label(v)) + '</h2>' +
      '<p>' + esc(stepLabel(v)) + ' · <b>' + resultLine(v) + '</b>' + (v.tot[2] ? ' · ' + v.tot[2] + ' not voting' : '') + (v.tot[3] + v.tot[4] ? ' · ' + (v.tot[3] + v.tot[4]) + ' excused' : '') +
      ' · <a href="' + esc(safeUrl(v.src)) + '" target="_blank" rel="noopener">Official tally ↗</a>' + (v.url ? ' · <a href="' + esc(safeUrl(v.url)) + '" target="_blank" rel="noopener">Bill page ↗</a>' : '') + '</p>';
  }

  // ---------------------------------------------------------------- lawmaker panel
  function memberCode(m) { return CUR && CUR.ch === m.ch ? (CUR.pos[m.id] || 'O') : null; }
  function photo(m) {
    return m.photo ? '<img class="ph" loading="lazy" src="data/photos/' + esc(m.id) + '.jpg" alt="" width="52" height="64">' : '<div class="initials" aria-hidden="true">' + initials(m.name) + '</div>';
  }
  function heldBy(m) {
    // A member not yet in office for this vote: show who voted for this seat's district then, but not
    // anyone still holding a seat there today (they appear on their own card).
    if (!CUR || CUR.ch !== m.ch || CUR.pos[m.id]) return '';
    const here = new Set(CUR_MEM.filter(x => x.ch === m.ch && x.d === m.d).map(x => x.id));
    const prev = Object.keys(CUR.pos).filter(id => dOf(id) === m.d && !here.has(id));
    if (!prev.length) return '';
    return '<p class="held-note">At the time of this vote, ' + (m.ch === 'h' ? esc(CFG.chambers.h.member.toLowerCase()) + ' district ' : 'district ') + esc(m.d) + ' was represented by ' +
      prev.map(id => esc(nameOf(id)) + ' (' + WORD[CUR.pos[id]] + ')').join(' and ') + '.</p>';
  }
  function profile(m) {
    const link = CFG.links.member.replace('{id}', encodeURIComponent(m.id));
    return '<dl class="profile">' +
      ((m.committees || []).length ? '<div><dt>Committees</dt><dd>' + m.committees.map(esc).join('<br>') + '</dd></div>' : '') +
      ((m.office || []).length || m.phone ? '<div><dt>' + esc(CFG.capital) + ' office</dt><dd>' + (m.office || []).map(esc).join('<br>') + (m.phone ? '<br><a href="tel:' + esc(m.phone.replace(/\D/g, '')) + '">' + esc(m.phone) + '</a>' : '') + '</dd></div>' : '') +
      '<div class="links">' + (m.email ? '<a href="mailto:' + esc(m.email) + '">' + esc(m.email) + '</a>' : '') + '<a href="' + esc(safeUrl(link)) + '" target="_blank" rel="noopener">Official page ↗</a></div></dl>';
  }
  function historyHtml(m) {
    const hd = histData.get(num(m.d));
    if (!hd) return '<p class="note" style="grid-column:1 / 4">Loading recent votes…</p>';
    const rows = (hd.members[m.id] || []).filter(([id]) => hd.votes[id]);
    if (!rows.length) return '<p class="note" style="grid-column:1 / 4">No recorded floor votes yet.</p>';
    return '<ul class="history">' + rows.slice(0, 25).map(([id, c]) => { const v = hd.votes[id];
      return '<li><button type="button" data-vote="' + id + '"><span class="d">' + apDate(v.date, false) + ' · </span>' + esc(v.bill ? v.bill + ': ' + stepLabel(v) + ' · ' + v.title : sentence(v.q)) + '</button>' + badge(c, true) + '</li>'; }).join('') + '</ul>';
  }
  function card(m, expanded) {
    const role = m.leader === 'h' ? 'Speaker of the House' : m.leader === 's' ? 'President of the Senate' : '';
    const future = m.since && m.since > TODAY;
    const meta = [PARTY[m.party] || m.party, 'District ' + m.d, role, future ? 'Takes office ' + apDate(m.since) : (m.since_exact && m.since >= CFG.term.start.slice(0, 4) - 4 + '' ? 'In office since ' + apDate(m.since) : '')].filter(Boolean).join(' · ');
    const code = memberCode(m), open = expanded || S.open.has(m.id);
    let h = '<article class="member' + (open ? ' big' : '') + '">' + photo(m) +
      '<div><div class="m-name">' + esc(CFG.chambers[m.ch].short) + ' ' + esc(m.name) + '</div><div class="m-meta">' + esc(meta) + '</div></div>' +
      '<div>' + (code ? badge(code) : '') + '</div>' + heldBy(m);
    if (!expanded) h += '<div class="m-actions"><button type="button" class="linkish" data-toggle="' + esc(m.id) + '" aria-expanded="' + open + '">' + (open ? 'Hide details' : 'Contact and recent votes') + '</button></div>';
    if (open) h += profile(m) + historyHtml(m);
    return h + '</article>';
  }
  function electedBlock(n, mySub) {
    const e = CFG.elected; if (!e) return '';
    const sen = e.s[n] || [];
    const subs = SUBS.filter(sd => num(sd) === n && (!mySub || sd === mySub));
    const dels = subs.flatMap(sd => (e.h[sd] || []).map(w => Object.assign({sd}, w)));
    if (!sen.length && !dels.length) return '';
    const li = w => '<li>' + esc(w.name) + (w.party ? ' (' + esc(w.party) + ')' : '') + (w.sd && w.sd !== n ? ' · ' + esc(w.sd) : '') + '</li>';
    return '<div class="elected"><h4>Elected ' + apDate(CFG.term.election) + ' · takes office ' + apDate(CFG.term.start) + '</h4>' +
      (sen.length ? '<b>' + esc(CFG.chambers.s.name) + '</b><ul>' + sen.map(li).join('') + '</ul>' : '') +
      (dels.length ? '<b>' + esc(CFG.chambers.h.name) + '</b><ul>' + dels.map(li).join('') + '</ul>' : '') +
      '<p class="note" style="margin:6px 0 0">Official results from the <a href="' + esc(safeUrl(CFG.links.elections)) + '" target="_blank" rel="noopener">State Board of Elections</a>.</p></div>';
  }
  function renderPanel() {
    const p = $('#panel'), n = S.dist;
    if (!n) {
      p.innerHTML = '<div class="kicker">Your lawmakers</div><h2>Pick a district</h2><p class="prompt">Enter your address above, click a district on the map, or choose one from the list to see its senator and ' + esc(CFG.chambers.h.member.toLowerCase()) + 's.</p>';
      return;
    }
    const sen = CUR_MEM.filter(m => m.ch === 's' && num(m.d) === n);
    const dels = CUR_MEM.filter(m => m.ch === 'h' && num(m.d) === n);
    const subsHere = SUBS.filter(sd => num(sd) === n);
    const split = subsHere.length > 1;
    const mySub = S.you && num(S.you) === n ? S.you : null;
    const county = (sen[0] || dels[0] || {}).county || '';
    const perDistrict = Math.round(CFG.chambers.h.seats / CFG.districts);
    let h = '<div class="kicker">' + (mySub ? 'Your lawmakers' : 'Legislative district') + '</div><h2>District ' + esc(n) + '</h2><p class="state-sub">' + esc(county) + '</p>';
    if (mySub && split) {
      const mine = dels.filter(m => m.d === mySub).length;
      h += '<p class="you-box">Your address is in <b>subdistrict ' + esc(mySub) + '</b>. District ' + esc(n) + '’s ' + esc(CFG.chambers.h.member.toLowerCase()) + 's are elected from ' + subsHere.length + ' subdistricts (' + subsHere.join(', ') + '). ' +
        (mine > 1 ? 'Your ' + mine + ' ' + esc(CFG.chambers.h.member.toLowerCase()) + 's are the ones elected from ' : 'Your ' + esc(CFG.chambers.h.member.toLowerCase()) + ' is the one elected from ') + esc(mySub) + '.</p>';
    } else if (mySub) h += '<p class="you-box">Your address is in District ' + esc(n) + '. The whole district elects all ' + perDistrict + ' ' + esc(CFG.chambers.h.member.toLowerCase()) + 's.</p>';
    else if (split) h += '<p class="you-box">' + esc(CFG.chambers.h.member) + 's here are elected from subdistricts ' + subsHere.join(', ') + '. Enter an address to see which one is yours.</p>';
    if (CUR) {
      const t = {}; Object.keys(CUR.pos).filter(id => num(dOf(id)) === n).forEach(id => { const c = CUR.pos[id]; t[c] = (t[c] || 0) + 1; });
      const parts = ['Y', 'N', 'X', 'E', 'A'].filter(c => t[c]).map(c => '<b>' + t[c] + '</b> ' + WORD[c]);
      h += '<p class="del-summary">On the vote on the map (' + esc(chName(CUR.ch)) + ', ' + apDate(CUR.date, false) + '), District ' + esc(n) + '’s ' + (CUR.ch === 'h' ? esc(CFG.chambers.h.member.toLowerCase()) + 's' : 'senator') + ': ' + (parts.join(' · ') || 'no record') + '</p>';
    }
    h += '<div class="chamber-head"><h3>' + esc(CFG.chambers.s.name) + '</h3><span>1 senator</span></div>' + (sen.length ? sen.map(m => card(m, !!mySub)).join('') : '<div class="vacant">Vacant</div>');
    const mine = mySub && split ? dels.filter(m => m.d === mySub) : dels;
    const others = mySub && split ? dels.filter(m => m.d !== mySub) : [];
    h += '<div class="chamber-head"><h3>' + esc(CFG.chambers.h.name) + '</h3><span>' + (mySub && split ? 'Subdistrict ' + esc(mySub) + ' · ' : '') + mine.length + ' ' + esc(CFG.chambers.h.member.toLowerCase()) + (mine.length === 1 ? '' : 's') + '</span></div>';
    h += mine.map(m => card(m, !!mySub)).join('');
    if (dels.length < perDistrict) h += '<div class="vacant">' + (perDistrict - dels.length) + ' seat' + (perDistrict - dels.length > 1 ? 's' : '') + ' in District ' + esc(n) + ' ' + (perDistrict - dels.length > 1 ? 'are' : 'is') + ' vacant on the official list.</div>';
    if (others.length) h += '<details class="others"><summary>Other ' + esc(CFG.chambers.h.member.toLowerCase()) + 's in District ' + esc(n) + ' (' + others.length + ')</summary>' + others.map(m => card(m, false)).join('') + '</details>';
    h += electedBlock(n, mySub && split ? mySub : null);
    p.innerHTML = h;
  }
  async function selectDistrict(n, sub, scroll) {
    if (!n) return;
    S.dist = n; S.you = sub || null; S.open.clear();
    $('#dist-select').value = n;
    renderPanel(); paintMap(); syncHash();
    if (scroll) $('#panel').scrollIntoView({behavior: smooth(), block: 'start'});
    try { histData.set(n, await once(histCache, n, 'data/history/' + n + '.json')); if (S.dist === n) renderPanel(); } catch (e) { /* recent votes are optional */ }
  }

  // ---------------------------------------------------------------- vote list
  function inTopic(v, k) { return k === 'all' || (k === 'hl' ? !!v.hl : (v.topics || []).includes(k)); }
  function matchesSearch(v) {
    if (!S.q) return true;
    const hay = (label(v) + ' ' + v.bill + ' ' + v.cross + ' ' + v.q + ' ' + v.act + ' ' + v.title).toLowerCase().replace(/[.\s]+/g, ' ');
    const words = S.q.toLowerCase().replace(/[.\s]+/g, ' ').trim().split(' ');
    return words.every(w => hay.includes(w)) || hay.replace(/ /g, '').includes(S.q.toLowerCase().replace(/[.\s]+/g, ''));
  }
  function filtered() { return INDEX.filter(v => (S.ch === 'all' || v.ch === S.ch) && inTopic(v, S.topic) && matchesSearch(v)); }
  function renderTopics() {
    const opts = [['all', 'All topics']].concat(HL.editor.length ? [['hl', '★ Editor’s highlights']] : []).concat(TOPICS.map(t => [t.id, t.name]));
    $('#topics').innerHTML = opts.map(([k, n]) => { const c = INDEX.filter(v => inTopic(v, k)).length; return (k === 'all' || c) ? '<button type="button" class="tchip" data-topic="' + k + '" aria-pressed="' + (S.topic === k) + '">' + esc(n) + ' <span>' + c + '</span></button>' : ''; }).join('');
  }
  function renderVotes() {
    const list = filtered(), shown = list.slice(0, S.shown);
    $('#vote-list').innerHTML = (shown.length ? '' : '<li class="empty">' + (INDEX.length ? 'No votes match these filters.' : 'No floor votes yet this term. They appear here the morning after each one.') + '</li>') + shown.map(v => {
      const sel = v.id === S.vote;
      return '<li class="vote-row' + (sel ? ' is-selected' : '') + '"><button type="button" class="vote-btn" data-vote="' + v.id + '" aria-pressed="' + sel + '">' +
        '<div class="v-top"><span class="chamber ' + v.ch + '">' + (v.ch === 'h' ? 'House' : 'Senate') + '</span><span>' + apDate(v.date) + '</span>' +
        (v.hl ? '<span class="star">★ Highlight</span>' : '') + (v.topics || []).map(k => TOPIC_NAME[k] ? '<span class="tag">' + esc(TOPIC_NAME[k]) + '</span>' : '').join('') +
        (sel ? '<span class="onmap">● On the map</span>' : '') + '</div>' +
        '<div class="v-title">' + esc(label(v)) + '</div><div class="v-q">' + esc(stepLabel(v)) + '</div></button>' +
        '<div class="v-foot"><span><b style="color:var(--ink)">' + resultLine(v) + '</b>' + (v.tot[2] ? ' · ' + v.tot[2] + ' not voting' : '') + (v.tot[3] + v.tot[4] ? ' · ' + (v.tot[3] + v.tot[4]) + ' excused' : '') + '</span>' +
        '<a href="' + esc(safeUrl(v.src)) + '" target="_blank" rel="noopener">Official tally ↗</a></div></li>';
    }).join('');
    $('#list-more').innerHTML = list.length > S.shown ? '<button type="button" class="btn btn-ghost" data-more-votes>Show more (' + fmt(list.length - S.shown) + ' left)</button>' : '';
    $('#list-more').hidden = list.length <= S.shown;
  }

  // ---------------------------------------------------------------- selection & hash
  async function selectVote(id) {
    if (!BYID[id]) return;
    S.vote = id;
    renderMapShows(); renderVotes(); renderHighlights(); syncHash();
    try { const v = await once(voteCache, id, 'data/votes/' + id + '.json'); if (S.vote !== id) return; CUR = v; }
    catch (e) { if (S.vote === id) $('#map-shows').insertAdjacentHTML('beforeend', '<p class="notice">This vote’s details could not be loaded. Please try again.</p>'); return; }
    paintMap(); renderMapShows(); renderPanel();
  }
  function smooth() { return matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'; }
  function showMap() { const r = $('#map-box').getBoundingClientRect(); if (r.top < 0 || r.bottom > window.innerHeight) $('#map-card').scrollIntoView({behavior: smooth(), block: 'start'}); }
  function syncHash() { history.replaceState(null, '', '#' + (S.you || S.dist || '') + (S.vote ? '/' + S.vote : '')); }
  function readHash() {
    const [a, id] = decodeURIComponent(location.hash.slice(1)).split('/');
    const sd = (a || '').toUpperCase().replace(/^0+/, '');
    return {sd: SUBS.includes(sd) ? sd : null, n: SUBS.some(x => num(x) === sd) ? sd : SUBS.includes(sd) ? num(sd) : null, id: id || null};
  }

  // ---------------------------------------------------------------- address lookup
  const status = $('#lk-status');
  function census(addr) {
    // The Census geocoder sends no CORS headers, so it is called the way it supports for web pages (JSONP).
    return new Promise((resolve, reject) => {
      const cb = 'rpGeo' + Date.now(), s = document.createElement('script');
      const t = setTimeout(() => { done(); reject(new Error('timeout')); }, 9000);
      function done() { clearTimeout(t); delete window[cb]; s.remove(); }
      window[cb] = d => { done(); resolve(d); };
      s.onerror = () => { done(); reject(new Error('network')); };
      s.src = 'https://geocoding.geo.census.gov/geocoder/geographies/onelineaddress?benchmark=Public_AR_Current&vintage=Current_Current&layers=56,58&format=jsonp&callback=' + cb + '&address=' + encodeURIComponent(addr);
      document.head.appendChild(s);
    });
  }
  async function districtAt(lon, lat) {
    const q = '?geometry=' + lon + ',' + lat + '&geometryType=esriGeometryPoint&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=DISTRICT&returnGeometry=false&f=json';
    const d = await getJSON(CFG.districtLayer + q);
    const f = (d.features || [])[0];
    return f ? String(f.attributes.DISTRICT).replace(/^0+/, '') : null;
  }
  async function stateGeocoder(addr) {
    const d = await getJSON(CFG.geocoder + '?SingleLine=' + encodeURIComponent(addr) + '&outSR=4326&maxLocations=1&f=json');
    const c = (d.candidates || [])[0];
    if (!c || c.score < 85) return null;
    return {where: c.address, sd: await districtAt(c.location.x, c.location.y)};
  }
  function showFound(sd, where) {
    const n = num(sd);
    status.textContent = (where ? 'Matched: ' + where + '. ' : '') + 'Senate district ' + n + (SUBS.length > CFG.districts && sd !== n ? ', ' + CFG.chambers.h.district + ' ' + sd : '') + '.';
    setZoom(zoomFor(sd));
    selectDistrict(n, SUBS.includes(sd) ? sd : null, true);
  }
  $('#lookup').addEventListener('submit', async e => {
    e.preventDefault();
    const addr = $('#addr').value.trim(); if (!addr) return;
    status.textContent = 'Looking up your district…';
    try {
      const d = await census(addr);
      const m = ((d.result || {}).addressMatches || [])[0];
      if (m) {
        const st = (m.matchedAddress.match(/, ([A-Z]{2}), \d{5}/) || [])[1];
        if (st && st !== ST) { status.innerHTML = 'That address is in ' + esc(st) + ', not ' + esc(CFG.name) + '. <a href="/states/" style="color:#fff">See all states ›</a>'; return; }
        const g = m.geographies || {}, k = re => { const x = Object.keys(g).find(y => re.test(y)); return x && g[x][0]; };
        const up = k(/Legislative Districts - Upper/), lo = k(/Legislative Districts - Lower/);
        if (up || lo) { showFound(String((lo || up).BASENAME).replace(/^0+/, ''), m.matchedAddress); return; }
      }
    } catch (err) { /* fall through to the state's own geocoder */ }
    try {
      const r = await stateGeocoder(addr);
      if (r && r.sd) { showFound(r.sd, r.where); return; }
      status.textContent = 'No match for that address in ' + CFG.name + '. Try adding the city and ZIP code, or pick a district on the map.';
    } catch (err) { status.textContent = 'The address services did not answer. Please try again in a minute, or pick a district on the map.'; }
  });
  $('#geo-btn').addEventListener('click', () => {
    if (!navigator.geolocation) { status.textContent = 'This browser cannot share a location. Try entering an address.'; return; }
    status.textContent = 'Finding your district…';
    navigator.geolocation.getCurrentPosition(async pos => {
      try { const sd = await districtAt(pos.coords.longitude.toFixed(5), pos.coords.latitude.toFixed(5)); if (sd) showFound(sd); else status.textContent = 'Your location does not appear to be in ' + CFG.name + '.'; }
      catch (err) { status.textContent = 'The district map service did not answer. Please try entering an address.'; }
    }, () => { status.textContent = 'Location was not shared. Try entering an address instead.'; }, {timeout: 10000, maximumAge: 300000});
  });
  $('#pick-btn').addEventListener('click', () => $('#map-card').scrollIntoView({behavior: smooth(), block: 'start'}));

  // ---------------------------------------------------------------- events
  document.addEventListener('click', e => {
    const t = e.target;
    const vb = t.closest('[data-vote]');
    if (vb) { selectVote(vb.dataset.vote); if (!vb.closest('#panel')) showMap(); return; }
    const z = t.closest('[data-z]'); if (z) { setZoom(+z.dataset.z); return; }
    if (t.closest('[data-jump]')) { const row = document.querySelector('.vote-row.is-selected'); (row || $('#votes-card')).scrollIntoView({behavior: smooth(), block: row ? 'center' : 'start'}); return; }
    const tg = t.closest('[data-toggle]');
    if (tg) { const id = tg.dataset.toggle; S.open.has(id) ? S.open.delete(id) : S.open.add(id); renderPanel(); const b = document.querySelector('[data-toggle="' + id + '"]'); if (b) b.focus(); return; }
    const cb = t.closest('[data-chamber]');
    if (cb) { S.ch = cb.dataset.chamber; S.shown = PAGE; document.querySelectorAll('[data-chamber]').forEach(b => b.setAttribute('aria-pressed', b === cb)); renderVotes(); return; }
    const tb = t.closest('[data-topic]'); if (tb) { S.topic = tb.dataset.topic; S.shown = PAGE; renderTopics(); renderVotes(); return; }
    const mb = t.closest('[data-more]'); if (mb) { const ol = mb.previousElementSibling; ol.classList.toggle('open'); mb.textContent = ol.classList.contains('open') ? 'Show fewer' : 'Show all ' + ol.children.length + ' votes'; return; }
    if (t.closest('[data-more-votes]')) { S.shown += PAGE; renderVotes(); }
  });
  $('#dist-select').addEventListener('change', e => { if (e.target.value) { setZoom(0); selectDistrict(e.target.value, null, true); } });
  let timer;
  $('#vote-search').addEventListener('input', e => { clearTimeout(timer); timer = setTimeout(() => { S.q = e.target.value.trim(); S.shown = PAGE; renderVotes(); }, 200); });
  window.addEventListener('resize', () => { clearTimeout(timer); timer = setTimeout(paintMap, 150); });

  // ---------------------------------------------------------------- about
  function renderAbout() {
    const L = CFG.links;
    const held = CFG.held.length ? '<dt>Tallies not shown yet</dt><dd>These official tallies could not be read automatically (for example, scanned copies) and are left out until they can be checked: ' +
      CFG.held.map(h => '<a href="' + esc(safeUrl(h.url)) + '" target="_blank" rel="noopener">' + esc(chName(h.ch)) + ' tally ' + h.seq + '</a>').join(', ') + '.</dd>' : '';
    $('#about').innerHTML = '<dl><dt>Sources</dt><dd>Floor votes, members, committees and office contacts: the <a href="' + esc(safeUrl(L.official)) + '" rel="noopener">' + esc(CFG.body) + '</a>, from its official roll call tallies. Photos: official portraits from the same site. District boundaries: the <a href="' + esc(safeUrl(L.boundaries)) + '" rel="noopener">Maryland Department of Planning</a> (2022 legislative districts); the map is drawn from the U.S. Census Bureau’s shoreline-trimmed copy of the same districts. Address lookup: the U.S. Census Bureau geocoder, with the State of Maryland’s geocoder as a backup. Who was elected: official results from the <a href="' + esc(safeUrl(L.elections)) + '" rel="noopener">State Board of Elections</a>.</dd>' +
      '<dt>Districts and subdistricts</dt><dd>' + esc(CFG.name) + ' has ' + CFG.districts + ' legislative districts. Each elects one senator and ' + Math.round(CFG.chambers.h.seats / CFG.districts) + ' ' + esc(CFG.chambers.h.member.toLowerCase()) + 's. In some districts the ' + esc(CFG.chambers.h.member.toLowerCase()) + 's are elected from smaller subdistricts (for example 42A, 42B and 42C); yours is the one for your subdistrict. Near a district line, the State Board of Elections’ <a href="' + esc(safeUrl(L.voter_lookup)) + '" rel="noopener">voter lookup</a> shows the district on your voter record.</dd>' +
      '<dt>How highlights work</dt><dd>Editor’s highlights are chosen by Res Plebis editors and may include a summary by our staff. Watchlist items are added automatically when a bill’s official subjects or title match a topic we follow, and carry no commentary.</dd></dl>' +
      '<dl><dt>What the terms mean</dt><dd><b>Yea / Nay:</b> a recorded yes or no. <b>Not voting:</b> present but no vote recorded. <b>Excused from voting</b> and <b>Excused (absent):</b> as listed in the official tally; the record does not give a reason. <b>Not in office:</b> the member was not serving when the vote happened. Outcomes (Passed, Rejected…) are as stated on the bill’s official page.</dd>' +
      '<dt>What is listed</dt><dd>Every floor roll call on a bill or resolution, and the votes that organize each chamber (such as electing its presiding officer). Quorum calls and ceremonial votes (honors and recognitions) are not listed. Committee votes are not included yet.</dd>' + held +
      '<dt>What this page does not do</dt><dd>It reports votes as recorded. It does not score, rate or rank lawmakers. Party is shown as listed by the General Assembly.</dd>' +
      '<dt>Corrections</dt><dd>If you spot an error, tell us and we will check it against the official record.</dd></dl>';
  }

  // ---------------------------------------------------------------- start
  async function init() {
    let mem;
    try {
      [CFG, mem, TOPICS, HL, INDEX, GEO] = await Promise.all(['data/state.json', 'data/members.json', 'data/topics.json', 'data/highlights.json',
        'data/votes.json', '/assets/maps/' + ST.toLowerCase() + '.json'].map(getJSON));
    } catch (e) {
      $('#notice').innerHTML = '<p class="notice">The data could not be loaded right now. Please refresh the page in a minute.</p>';
      $('#map-shows').innerHTML = '';
      return;
    }
    CUR_MEM = mem.current.map(m => Object.assign({current: true}, m));
    ALL = CUR_MEM.concat(mem.former.map(m => Object.assign({current: false}, m)));
    ALL.forEach(m => { BY_MID[m.id] = m; });
    SUBS = Object.keys(GEO.d);
    ZOOMS = [['All ' + CFG.name, null]].concat(CFG.zooms);
    TOPICS.forEach(t => { TOPIC_NAME[t.id] = t.name; });
    HL.editor.concat(HL.watch).forEach(c => { HL_BY_ID[c.id] = c; });
    INDEX.forEach(v => { BYID[v.id] = v; });
    const upd = [];
    if (CFG.latestVote) upd.push('Latest vote ' + apDate(CFG.latestVote));
    if (CFG.lastChecked) upd.push('Checked ' + apDate(new Date(CFG.lastChecked).toLocaleDateString('en-CA', {timeZone: 'America/New_York'})));
    $('#updated').textContent = 'Official records from the ' + CFG.body + ' · Updated daily' + (upd.length ? ' · ' + upd.join(' · ') : '');
    $('#seg-h').textContent = CFG.chambers.h.name.replace(/^House of Delegates$/, 'House');
    let notes = '';
    if (CFG.transition) notes += '<p class="transition"><b>New legislature.</b> Members elected ' + apDate(CFG.term.election) + ' take office when the session opens <b>' + apDate(CFG.term.start) + '</b>. Until then this page shows the members serving now' + (CFG.elected ? ', and each district lists who was elected.' : '. Each district will list who was elected once the results are official.') + '</p>';
    if (!INDEX.length) notes += '<p class="transition"><b>No floor votes yet this term.</b> The ' + apDate(CFG.term.start).replace(/, \d{4}$/, '') + ' session opening starts the record; each vote appears here the morning after it happens.</p>';
    $('#notice').innerHTML = notes;
    $('#dist-select').innerHTML = '<option value="">Choose a district…</option>' + Array.from({length: CFG.districts}, (_, i) => String(i + 1)).map(n => {
      const ss = SUBS.filter(sd => num(sd) === n); return '<option value="' + n + '">District ' + n + (ss.length > 1 ? ' (' + ss.join(', ') + ')' : '') + '</option>'; }).join('');
    renderAbout();
    const hash = readHash();
    const firstCard = HL.editor.concat(HL.watch).find(c => c.steps.some(id => BYID[id]));
    S.vote = (hash.id && BYID[hash.id]) ? hash.id : firstCard ? newestId(firstCard.steps.filter(id => BYID[id])) : (INDEX[0] && INDEX[0].id) || null;
    drawMap();
    setZoom(hash.sd ? zoomFor(hash.sd) : 0);
    renderHighlights(); renderTopics(); renderVotes(); renderMapShows(); renderPanel();
    if (S.vote) selectVote(S.vote);
    if (hash.n) selectDistrict(hash.n, hash.sd, false);
  }
  init();
})();

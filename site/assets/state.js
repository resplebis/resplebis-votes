/* Res Plebis · Home State: one state legislature's page (the same script serves every state).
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
  const PARTY = {D:'Democrat', R:'Republican', I:'Independent', U:'Unaffiliated', G:'Green', L:'Libertarian', NPA:'No party affiliation'};
  const PAGE = 40;

  // ---------------------------------------------------------------- state
  // Two district layouts. "nested" (Maryland): one map; delegate districts such as 42A sit inside Senate
  // District 42, S.dist is the district number and S.you the reader's subdistrict. "separate" (Virginia):
  // House and Senate districts are drawn separately and do not line up, so there are two map layers
  // (S.layer), S.dist is a chamber and number ("h78", "s14") and S.you holds both of the reader's districts.
  const S = {vote: null, dist: null, you: null, ch: 'all', topic: 'all', q: '', shown: PAGE, zoom: 0, open: new Set(), layer: 'h'};
  let CFG = {}, CUR_MEM = [], ALL = [], BY_MID = {}, TOPICS = [], TOPIC_NAME = {}, HL = {editor: [], watch: []}, HL_BY_ID = {};
  // "wards" (D.C.): one chamber; 8 ward members on the map, and citywide (at-large, "AL") members
  // listed with each vote. S.dist and S.you are a ward number.
  let INDEX = [], BYID = {}, CUR = null, GEO = null, SUBS = [], ZOOMS = [], SEP = false, WARDS = false;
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
  // The word for each chamber's map ('House', or New York's 'Assembly').
  const chWord = ch => ch !== 'h' ? 'Senate' : /^House/.test(CFG.chambers.h.name) ? 'House' : CFG.chambers.h.name;
  // The district shapes on the map now, and the file each member's recent votes are filed under.
  const LD = () => SEP ? GEO.layers[layerKey()] : GEO.d;
  // Michigan: Senate votes before 2027 are drawn on the Senate districts used then (CFG.oldLines), all else on today's.
  const oldLines = v => (v && CFG.oldLines && CFG.oldLines[v.ch] && v.date < CFG.oldLines[v.ch].before) ? CFG.oldLines[v.ch] : null;
  const oldMap = () => { const v = BYID[S.vote]; return SEP && v && v.ch === S.layer ? oldLines(v) : null; };
  const layerKey = () => { const o = oldMap(); return o ? o.layer : S.layer; };
  const UNITS = () => Object.keys(LD());
  const areaOf = m => SEP ? m.ch + m.d : WARDS ? m.d : num(m.d);
  // A member's title inside a sentence: 'delegate', 'representative', but New York's 'Assembly member' keeps its capital.
  const memberWord = ch => CFG.chambers[ch].member.replace(/^(?!Assembly\b)\S+/, w => w.toLowerCase());
  // Massachusetts names its districts ('10th Bristol District'); CFG.dnames has each one's official name.
  const distName = key => CFG.dnames ? CFG.dnames[key] || key.slice(1) + ' District' : chWord(key[0]) + ' District ' + key.slice(1);
  // Named districts are listed by county, then number ('Bristol 10' for the 10th Bristol).
  const ORD = {first: 1, second: 2, third: 3, fourth: 4, fifth: 5, sixth: 6, seventh: 7, eighth: 8, ninth: 9, tenth: 10};
  const sortName = key => distName(key).replace(/^(\d+)(?:st|nd|rd|th)\s+(.*)$/i, '$2 $1').replace(/^(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+(.*)$/i, (_, o, r) => r + ' ' + ORD[o.toLowerCase()]);
  const seatName = d => d === 'AL' ? 'At-large' : 'Ward ' + d;
  // Is the map shaded by the vote on it? (In the separate layout, only on that vote's chamber's map.)
  const shading = () => !!CUR && (!SEP || CUR.ch === S.layer);
  // "12 not voting · 1 abstained": the tally words this state uses, from tot = [Y, N, X, E, A].
  function others(v) {
    return (CFG.tally || [['X', 'not voting'], ['EA', 'excused']]).map(([codes, word]) => {
      const n = codes.split('').reduce((a, c) => a + (v.tot['YNXEA'.indexOf(c)] || 0), 0);
      return n ? ' · ' + n + ' ' + word : '';
    }).join('');
  }
  const newestId = ids => ids.slice().sort((a, b) => (BYID[b].date.localeCompare(BYID[a].date)) || (BYID[b].seq - BYID[a].seq))[0];
  // Organizing votes arrive in capitals ("ELECTION OF THE PRESIDENT OF THE SENATE"); show them in sentence case.
  function sentence(s) {
    s = (s || '').trim();
    return s.replace(/^[A-Z][A-Z ,.'-]+?(?=\s+[A-Z][a-z]|$)/, m => (m.charAt(0) + m.slice(1).toLowerCase())
      .replace(/\b(senate|house|president|speaker|pro tem|rules?)\b/g, w => w.replace(/\b\w/g, c => c.toUpperCase())));
  }
  function initials(name) { const p = name.replace(/\(.*?\)|["“”].*?["“”]/g, '').replace(/(,?\s+(Jr|Sr|II|III|IV|MD|PhD|DMD|Esq)\b\.?)+\s*$/i, '').trim().split(/\s+/); return (p[0][0] + p[p.length - 1][0]).toUpperCase(); }

  // ---------------------------------------------------------------- vote labels
  function amd(q) { const m = (q || '').match(/^FLA\s+(.*?)\s*\/(\d+\/\d+)/); return m ? 'Floor Amendment ' + m[2] + ' (' + m[1] + ')' : q; }
  function stepLabel(v) {
    if (v.act) return v.res ? v.act.replace(new RegExp('\\s*' + v.res + '\\s*$'), '') : v.act;
    return v.bill ? amd(v.q).replace(/^On /, '') : sentence(v.q);
  }
  function blockList(v, max) {
    const b = v.blk || [];
    return b.length > max ? b.slice(0, max).join(', ') + ' and ' + (b.length - max) + ' more' : b.join(', ');
  }
  function label(v) {
    const h = v.hl && !v.now && HL_BY_ID[v.hl];          // before a bill was retitled, a vote keeps its own title
    if (h) return (h.short || h.headline) + ' (' + (v.blk && v.blk.length > 1 ? 'block vote' : v.bill) + '): ' + stepLabel(v);
    if (v.blk && v.blk.length > 1) return v.title + ': ' + blockList(v, 4);
    return v.bill ? v.bill + ': ' + v.title : sentence(v.q);
  }
  const resultLine = v => (v.res ? esc(v.res) + ' ' : '') + fmt(v.tot[0]) + '–' + fmt(v.tot[1]);
  function badge(code, small) { return '<span class="badge ' + (WORD[code] ? code : 'other') + (small ? ' sm' : '') + '">' + (code === 'Y' ? '✓ ' : code === 'N' ? '✕ ' : '') + esc(WORD[code] || code) + '</span>'; }

  // ---------------------------------------------------------------- highlights & watchlist
  function stepsHtml(card) {
    const steps = card.steps.filter(id => BYID[id]);
    const chambers = Object.keys(CFG.chambers).filter(ch => steps.some(id => BYID[id].ch === ch))
      .sort((a, b) => steps.filter(i => BYID[i].ch === a).map(i => BYID[i].date).sort()[0].localeCompare(steps.filter(i => BYID[i].ch === b).map(i => BYID[i].date).sort()[0]));
    let h = '';
    for (const ch of chambers) {
      const list = steps.filter(id => BYID[id].ch === ch), long = list.length > 3;
      h += '<div class="ch-label">' + esc(chName(ch)) + '</div><ol class="steps' + (long ? ' long' : '') + '">' + list.map(id => {
        const v = BYID[id];
        return '<li class="' + (id === S.vote ? 'on' : '') + '"><span class="d">' + apDate(v.date, false) + '</span>' +
          '<button type="button" class="step" data-vote="' + id + '" title="Show on the map">' + esc(stepLabel(v)) + (v.now ? '<span class="then">' + (CFG.st === 'GA' ? 'Text voted on: “' + esc(v.title) + '”' : 'Titled “' + esc(v.title) + '” on this roll call') + '</span>' : '') + '</button>' +
          '<span class="res"><b>' + esc(v.res || '') + '</b> ' + v.tot[0] + '–' + v.tot[1] + '</span></li>';
      }).join('') + '</ol>' + (long ? '<button type="button" class="linkish more-steps" data-more>Show all ' + list.length + ' votes</button>' : '');
    }
    if (card.waiting) h += '<div class="ch-label">' + esc(chName(card.waiting)) + '</div><p class="pending">No floor vote yet. ' + (CFG.late ? esc(CFG.late) : 'Votes in the ' + esc(chName(card.waiting)) + ' will appear here automatically the morning after they happen.') + '</p>';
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
  // New Hampshire: a floterial House district is laid over two or more others ("Belknap 08" over "Belknap 03" and
  // "Belknap 04"). The map draws the others; each one also counts the floterial district's representatives.
  const over = () => CFG.over || {};          // CFG arrives with the page's data
  const inArea = (d, sd) => d === sd || (over()[d] || []).includes(sd);
  const floatersOver = sd => Object.keys(over()).filter(f => over()[f].includes(sd));
  function unitVoters(sd) {
    if (!shading()) return [];
    return Object.keys(CUR.pos).filter(id => SEP ? inArea(dOf(id), sd) : WARDS || CUR.ch === 'h' ? dOf(id) === sd : num(dOf(id)) === num(sd));
  }
  function counts(sd) {
    const t = [0, 0, 0];
    unitVoters(sd).forEach(id => { const c = CUR.pos[id]; if (c === 'Y') t[0]++; else if (c === 'N') t[1]++; else t[2]++; });
    return t;
  }
  function binOf(sd) {
    if (!shading()) return 'idle';
    const t = counts(sd), k = t[0] + t[1];
    if (!k) return 'none';
    return shareBin(t[0] / k);
  }
  const shareBin = s => s === 1 ? 'ya' : s >= 0.6 ? 'ym' : s > 0.4 ? 'sp' : s > 0 ? 'nm' : 'na';
  // The legend lists only the shades this map can show. With one lawmaker per district (every Senate, and
  // most Houses) a district voted Yea or Nay, never "Mostly" or "Divided"; two per district (New Jersey's
  // Assembly) can also split evenly; three (some Maryland districts) can give any shade.
  function legendHtml() {
    const most = Math.max(1, ...UNITS().map(sd => unitVoters(sd).length)), can = new Set();
    for (let k = 1; k <= most; k++) for (let y = 0; y <= k; y++) can.add(shareBin(y / k));
    const one = most === 1, word = {ya: one ? 'Yea' : BIN.ya.label, na: one ? 'Nay' : BIN.na.label, none: one ? 'No Yea or Nay vote' : BIN.none.label};
    return ['ya','ym','sp','nm','na'].filter(k => can.has(k)).concat('none').map(k => '<span><span class="sw" style="background:' +
      (k === 'none' ? 'repeating-linear-gradient(45deg,#F1EDE5 0 3px,#CFC8BC 3px 5px)' : BIN[k].fill) + '"></span>' + (word[k] || BIN[k].label) + '</span>').join('');
  }
  let drawn = '';          // the layer on the page now
  function drawMap() {
    const svg = $('#map'), P = LD(), units = UNITS(), o = oldMap(), was = o ? ' (' + o.label + ')' : '';
    drawn = SEP ? layerKey() : '';
    svg.setAttribute('viewBox', '0 0 ' + GEO.w + ' ' + GEO.h);
    svg.classList.toggle('tall', GEO.h > GEO.w * 1.1);          // a tall state (Delaware): the map's height is capped
    let h = '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#F1EDE5"/><line x1="0" y1="0" x2="0" y2="6" stroke="#CFC8BC" stroke-width="2"/></pattern></defs>';
    // Thick white lines underneath, fills on top, then thin lines: district borders read heavier than subdistrict borders.
    h += '<g>' + units.map(sd => '<path class="under" data-sd="' + sd + '" d="' + P[sd] + '" stroke="#fff" stroke-width="2.6" stroke-linejoin="round"/>').join('') + '</g>';
    h += '<g>' + units.map(sd => '<path class="ld" data-sd="' + sd + '" d="' + P[sd] + '"><title>' + (SEP ? distName(S.layer + sd) + was : WARDS ? seatName(sd) : 'District ' + sd) + '</title></path>').join('') + '</g>';
    h += '<g pointer-events="none">' + units.map(sd => '<path d="' + P[sd] + '" fill="none" stroke="rgba(255,255,255,.85)" stroke-width=".6"/>').join('') + '</g>';
    h += '<g id="g-sel"></g><g id="g-lbl"></g>';
    svg.innerHTML = h;
    const lbl = [];
    if (!CFG.dnames) svg.querySelectorAll('path.ld').forEach(p => { const b = p.getBBox(), at = labelAt(p, b); lbl.push('<text class="lbl" data-sd="' + p.dataset.sd + '" data-a="' + (b.width * b.height).toFixed(0) + '" x="' + at.x.toFixed(1) + '" y="' + at.y.toFixed(1) + '">' + p.dataset.sd + '</text>'); });
    $('#g-lbl').innerHTML = lbl.join('');
    svg.classList.remove('loading');
  }
  // Where a district's number goes: the middle of its box, or, when that is outside the district or near its edge (an L shape, a ring),
  // the point inside it farthest from its edges, looked for on a grid.
  function labelAt(p, b) {
    const mid = new DOMPoint(b.x + b.width / 2, b.y + b.height / 2), N = 24;
    const m = Math.min(b.width, b.height) * 0.18, k = m * 0.7;
    if (!p.isPointInFill || [[0, 0], [m, 0], [-m, 0], [0, m], [0, -m], [k, k], [k, -k], [-k, k], [-k, -k]].every(o => p.isPointInFill(new DOMPoint(mid.x + o[0], mid.y + o[1])))) return mid;
    const at = (i, j) => new DOMPoint(b.x + b.width * i / N, b.y + b.height * j / N), out = [], ins = [];
    for (let i = 0; i <= N; i++) for (let j = 0; j <= N; j++) { const q = at(i, j); (i % N && j % N && p.isPointInFill(q) ? ins : out).push(q); }
    let best = mid, far = -1;
    for (const q of ins) { const d = Math.min(...out.map(o => Math.hypot(o.x - q.x, o.y - q.y))); if (d > far) { far = d; best = q; } }
    return best;
  }
  function bindMap() {
    const svg = $('#map'), tip = $('#tip'), box = $('#map-box');
    svg.addEventListener('pointermove', e => {
      const p = e.target.closest('path.ld');
      if (!p || e.pointerType === 'touch') { tip.classList.remove('on'); return; }
      tip.innerHTML = tipHtml(p.dataset.sd);
      const r = box.getBoundingClientRect(); let x = e.clientX - r.left + 14; if (x + 230 > r.width) x = e.clientX - r.left - 230;
      tip.style.left = x + 'px'; tip.style.top = (e.clientY - r.top + 14) + 'px'; tip.classList.add('on');
    });
    svg.addEventListener('pointerleave', () => tip.classList.remove('on'));
    svg.addEventListener('click', e => {
      const p = e.target.closest('path.ld'), sd = p && (oldMap() ? todayAt(e) : p.dataset.sd);
      if (sd) selectDistrict(SEP ? S.layer + sd : num(sd), null, true);
    });
  }
  // On a map of earlier districts: today's district at the place clicked.
  function todayAt(e) {
    const svg = $('#map'), pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    const ctx = document.createElement('canvas').getContext('2d'), P = GEO.layers[S.layer];
    return Object.keys(P).find(sd => ctx.isPointInPath(new Path2D(P[sd]), pt.x, pt.y, 'evenodd')) || null;
  }
  function tipHtml(sd) {
    const o = oldMap(), label = '<b>' + (SEP ? esc(distName(S.layer + sd)) : WARDS ? esc(seatName(sd)) : 'District ' + esc(CUR && CUR.ch === 's' ? num(sd) : sd)) + '</b>' + (o ? '<span class="muted">' + esc(o.label.charAt(0).toUpperCase() + o.label.slice(1)) + '</span><br>' : '');
    if (!shading()) {
      const ms = CUR_MEM.filter(m => SEP ? m.ch === S.layer && inArea(m.d, sd) : WARDS ? m.d === sd : m.ch === 'h' ? m.d === sd : num(m.d) === num(sd));
      return label + ms.map(m => esc(m.name) + (m.party ? ' (' + esc(m.party) + ')' : '')).join('<br>');
    }
    const ids = unitVoters(sd);
    return label + (ids.length ? ids.map(id => esc(nameOf(id)) + (BY_MID[id] && BY_MID[id].party ? ' (' + esc(BY_MID[id].party) + ')' : '') + ': ' + WORD[CUR.pos[id]]).join('<br>') : '<span class="muted">No record</span>');
  }
  function paintMap() {
    const svg = $('#map'); if (!GEO) return;
    const bins = {}; UNITS().forEach(sd => { bins[sd] = BIN[binOf(sd)]; });
    svg.querySelectorAll('path.under, path.ld').forEach(p => p.setAttribute('fill', bins[p.dataset.sd].fill));
    const vb = svg.viewBox.baseVal, r = svg.getBoundingClientRect(), upp = Math.max(vb.width / (r.width || 600), r.height ? vb.height / r.height : 0);
    svg.style.setProperty('--lf', (10 * upp).toFixed(2) + 'px');
    svg.querySelectorAll('.lbl').forEach(t => { t.setAttribute('fill', bins[t.dataset.sd].ink); t.style.display = (+t.dataset.a / (upp * upp) > 700) ? '' : 'none'; });
    const P = SEP ? GEO.layers[S.layer] : LD(), sw = w => ' stroke-width="' + (w * upp).toFixed(2) + '"';
    let sel = '';
    if (SEP) {
      if (S.dist && S.dist[0] === S.layer) (P[S.dist.slice(1)] ? [S.dist.slice(1)] : over()[S.dist.slice(1)] || []).forEach(sd => { if (P[sd]) sel += '<path class="sel"' + sw(2.6) + ' d="' + P[sd] + '"/>'; });
      if (S.you && P[S.you[S.layer]]) sel += '<path class="you"' + sw(1.8) + ' d="' + P[S.you[S.layer]] + '"/>';
    } else {
      if (S.dist) sel += SUBS.filter(sd => num(sd) === S.dist).map(sd => '<path class="sel"' + sw(2.6) + ' d="' + GEO.d[sd] + '"/>').join('');
      if (S.you && GEO.d[S.you]) sel += '<path class="you"' + sw(1.8) + ' d="' + GEO.d[S.you] + '"/>';
    }
    $('#g-sel').innerHTML = sel;
    $('#legend').innerHTML = shading() ? legendHtml() : '';
    $('#legend-note').textContent = !shading() ? (SEP && CUR ? 'This map shows ' + chWord(S.layer) + ' districts; the vote above was in the ' + chName(CUR.ch) + '. Switch to the ' + chWord(CUR.ch) + ' map to see it.' : '') :
      (SEP ? (CUR.ch === 'h' && Object.keys(over()).length ? 'Each district is shaded by how its ' + memberWord('h') + 's voted, counting the ' + memberWord('h') + 's of any floterial district laid over it.' : 'Each district is shaded by its ' + memberWord(CUR.ch) + '’s vote.' + (oldMap() ? ' ' + oldMap().note + (S.dist && S.dist[0] === S.layer || S.you ? ' The outline is today’s district.' : '') : '')) : WARDS ? 'Each ward is shaded by its ward Councilmember’s vote.' : CUR.ch === 'h' ? 'Each district' + (SUBS.length > CFG.districts ? ' or subdistrict' : '') + ' is shaded by how its ' + memberWord('h') + 's voted.' : 'Each district is shaded by its senator’s vote.') + ' Only Yea and Nay votes count toward the shading.';
    if (WARDS) renderCitywide();
    renderMapTable();
  }
  // D.C.: the five members elected citywide are not on the ward map; list how each voted.
  function renderCitywide() {
    let box = $('#citywide');
    if (!box) { $('#legend-note').insertAdjacentHTML('afterend', '<div id="citywide" class="citywide"></div>'); box = $('#citywide'); }
    const ms = CUR_MEM.filter(m => m.d === 'AL').sort((a, b) => (b.leader ? 1 : 0) - (a.leader ? 1 : 0) || a.last.localeCompare(b.last));
    const ids = CUR ? Object.keys(CUR.pos).filter(id => dOf(id) === 'AL') : [];
    const extra = ids.filter(id => !ms.some(m => m.id === id));          // citywide members who have since left
    box.innerHTML = '<div class="kicker">Elected citywide (all of D.C.)</div><ul>' +
      ms.map(m => '<li><span>' + esc((m.title === 'Chairman' ? 'Chairman ' : '') + m.name) + '</span>' + (CUR ? badge(CUR.pos[m.id] || 'O', true) : '') + '</li>').join('') +
      extra.map(id => '<li><span>' + esc(nameOf(id)) + ' <span class="muted">(then in office)</span></span>' + badge(CUR.pos[id], true) + '</li>').join('') + '</ul>';
  }
  // A map view is a list of district codes (Maryland) or a [west, south, east, north] box in degrees.
  function viewBoxOf(list) {
    const svg = $('#map');
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    if (typeof list[0] === 'number' && GEO.proj) {
      const p = GEO.proj, X = lon => (lon * p.k - p.minx) * p.s, Y = lat => (-lat - p.miny) * p.s;
      x0 = X(list[0]); x1 = X(list[2]); y0 = Y(list[3]); y1 = Y(list[1]);
    } else {
      svg.querySelectorAll('path.ld').forEach(p => { if (!list.includes(p.dataset.sd)) return; const b = p.getBBox(); x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y); x1 = Math.max(x1, b.x + b.width); y1 = Math.max(y1, b.y + b.height); });
    }
    return [x0, y0, x1, y1];
  }
  function setZoom(i) {
    S.zoom = i;
    const svg = $('#map'), list = ZOOMS[i][1];
    if (!list) svg.setAttribute('viewBox', '0 0 ' + GEO.w + ' ' + GEO.h);
    else {
      let [x0, y0, x1, y1] = viewBoxOf(list);
      // A zoomed view takes the shape of the map box (for a tall state, the capped box), so it fills it.
      const r = svg.getBoundingClientRect(), ar = svg.classList.contains('tall') && r.width && r.height ? r.width / r.height : GEO.w / GEO.h;
      let w = x1 - x0, h = y1 - y0;
      if (w / h < ar) { const nw = h * ar; x0 -= (nw - w) / 2; w = nw; } else { const nh = w / ar; y0 -= (nh - h) / 2; h = nh; }
      svg.setAttribute('viewBox', [x0 - w * .04, y0 - h * .04, w * 1.08, h * 1.08].map(n => n.toFixed(1)).join(' '));
    }
    $('#zoom').innerHTML = (SEP ? '<span class="layers" role="group" aria-label="Which districts to show">' + ['h', 's'].map(ch => '<button type="button" data-layer="' + ch + '" aria-pressed="' + (S.layer === ch) + '">' + chWord(ch) + ' districts</button>').join('') + '</span>' : '') +
      (ZOOMS.length > 1 ? ZOOMS.map((z, k) => '<button type="button" data-z="' + k + '" aria-pressed="' + (k === i) + '">' + esc(z[0]) + '</button>').join('') : '');
    paintMap();
  }
  function zoomFor(sd) {
    const k = ZOOMS.findIndex((z, j) => {
      if (!j) return false;
      if (typeof z[1][0] !== 'number') return z[1].includes(sd);
      const p = document.querySelector('#map path.ld[data-sd="' + sd + '"]'); if (!p) return false;
      const b = oldMap() ? boxOf(GEO.layers[S.layer][sd]) : p.getBBox(), [x0, y0, x1, y1] = viewBoxOf(z[1]), cx = b.x + b.width / 2, cy = b.y + b.height / 2;
      return cx >= x0 && cx <= x1 && cy >= y0 && cy <= y1 && b.width < (x1 - x0) * 0.9;
    });
    return k > 0 ? k : 0;
  }
  function boxOf(path) {
    const n = (path || '').match(/-?\d+(?:\.\d+)?/g) || ['0', '0'], xs = n.filter((_, i) => !(i % 2)).map(Number), ys = n.filter((_, i) => i % 2).map(Number);
    const x = Math.min(...xs), y = Math.min(...ys);
    return {x, y, width: Math.max(...xs) - x, height: Math.max(...ys) - y};
  }
  // Switch between the House and Senate maps (separate layout). A vote from the other chamber stays
  // selected; the map then says it shows the other chamber's districts.
  function setLayer(ch) {
    if (!SEP || S.layer === ch) return;
    S.layer = ch;
    drawMap(); setZoom(S.zoom);
  }
  function renderMapTable() {
    if (!shading()) { $('#map-table').innerHTML = '<p class="note">Pick a vote to see totals by district.</p>'; return; }
    const units = SEP ? UNITS() : CUR.ch === 'h' ? SUBS : [...new Set(SUBS.map(num))];
    $('#map-table').innerHTML = '<table><thead><tr><th scope="col">District</th><th scope="col">Yea</th><th scope="col">Nay</th><th scope="col">Other</th></tr></thead><tbody>' +
      units.map(u => { const t = counts(u); return '<tr><td>' + (SEP && CFG.dnames ? esc(distName(CUR.ch + u)) : u) + '</td><td>' + t[0] + '</td><td>' + t[1] + '</td><td>' + t[2] + '</td></tr>'; }).join('') + '</tbody></table>';
  }
  function renderMapShows() {
    const v = BYID[S.vote];
    if (!v) {
      $('#map-shows').innerHTML = '<div class="kicker">District map</div><h2>' + (INDEX.length ? 'Pick a vote to shade the map' : WARDS ? 'Votes appear here once they are recorded' : 'Floor votes appear here once the session is under way') + '</h2><p>Click a ' + (WARDS ? 'ward to see its Councilmembers' : 'district to see its lawmakers') + '.</p>';
      return;
    }
    const notes = [];
    if (v.blk && v.blk.length > 1) notes.push('One roll call took up all of these bills together: ' + esc(v.blk.join(', ')) + '.');
    if (v.chair) notes.push('The Senate tied, and the Lieutenant Governor, who presides, voted ' + esc(WORD[v.chair] || v.chair) + ' to break the tie.');
    else if (['VA', 'NC', 'CT'].includes(CFG.st) && v.ch === 's' && v.tot[0] === v.tot[1] && /Passed|Agreed|Adopted|Concurred/.test(v.res || '')) notes.push('The senators’ votes are tied. In ' + esc(CFG.name) + ' the Lieutenant Governor, who presides over the Senate, may break a tie; the official record of this vote does not list that vote.');
    // North Carolina: a bill can be rewritten and retitled after a chamber votes on it.
    if (v.swap) notes.push('Before this vote, the ' + esc(chName(v.swap)) + ' adopted an amendment that replaced the bill’s whole text. The bill’s official name, shown here, may not describe that text.');
    if (v.now && CFG.st === 'GA') notes.push('The title above is from the text voted on. The bill’s official name is “' + esc(v.now) + (/[.?!…]$/.test(v.now) ? '' : '.') + '” A chamber can change or replace a bill’s text while its number and official name stay the same.');
    else if (v.now) notes.push('“' + esc(v.title) + '” is ' + (CFG.st === 'SC' ? 'from the title printed with this vote.' : 'the title printed on this roll call.') + ' The bill’s title today is “' + esc(v.now) + (/[.?!…]$/.test(v.now) ? '' : '.') + '” A bill’s contents can change along with its title.');
    if (CUR && CUR.id === v.id && CUR.sum) notes.push('<b>' + esc(CFG.sumLabel || 'Official summary') + '</b> (' + esc(CUR.sumNote || CFG.sumNote || 'of the bill’s latest version') + '): ' + esc(CUR.sum));
    if (v.note) notes.push(esc(v.note));
    if (v.printed) notes.push('The bill’s official history lists this vote as ' + v.printed[0] + '–' + v.printed[1] + (v.printed[2] ? ' with ' + v.printed[2] + ' abstaining' : '') +
      '. The member-by-member record, shown here, has ' + v.tot[0] + '–' + v.tot[1] + (v.tot[4] ? ' with ' + v.tot[4] + ' abstaining' : '') + '.');
    $('#map-shows').innerHTML = '<div class="shows-top"><div class="kicker">Map shows · ' + esc(chName(v.ch)) + ' · ' + apDate(v.date) + '</div>' +
      '<button type="button" class="linkish" data-jump>Pick another vote ↓</button></div><h2' + (v.now && CFG.st === 'GA' ? ' style="display:block"' : '') + '>' + esc(label(v)) + '</h2>' +          // phones cut titles; these are written to name the main parts
      '<p>' + esc(stepLabel(v)) + ' · <b>' + resultLine(v) + '</b>' + others(v) +
      ' · <a href="' + esc(safeUrl(v.src)) + '" target="_blank" rel="noopener">Official tally ↗</a>' + (v.url && v.url !== v.src ? ' · <a href="' + esc(safeUrl(v.url)) + '" target="_blank" rel="noopener">Bill page ↗</a>' : '') + '</p>' +
      notes.map(n => '<p class="note">' + n + '</p>').join('');
  }

  // ---------------------------------------------------------------- lawmaker panel
  function memberCode(m) { return CUR && CUR.ch === m.ch ? (CUR.pos[m.id] || 'O') : null; }
  function photo(m) {
    return m.photo ? '<img class="ph" loading="lazy" src="data/photos/' + esc(m.id) + '.jpg" alt="" width="52" height="64">' : '<div class="initials" aria-hidden="true">' + initials(m.name) + '</div>';
  }
  function heldBy(m) {
    // A member not yet in office for this vote: show who voted for this seat's district then, but not
    // anyone still holding a seat there today (they appear on their own card).
    if (!CUR || CUR.ch !== m.ch || CUR.pos[m.id] || (WARDS && m.d === 'AL')) return '';
    if (oldLines(CUR)) return '';          // the same number was a different area then
    const here = new Set(CUR_MEM.filter(x => x.ch === m.ch && x.d === m.d).map(x => x.id));
    const prev = Object.keys(CUR.pos).filter(id => dOf(id) === m.d && !here.has(id));
    if (!prev.length) return '';
    return '<p class="held-note">At the time of this vote, ' + (SEP ? esc(distName(m.ch + m.d)) : WARDS ? esc(seatName(m.d)) : (m.ch === 'h' ? esc(memberWord('h')) + ' district ' : 'district ') + esc(m.d)) + ' was represented by ' +
      prev.map(id => esc(nameOf(id)) + ' (' + WORD[CUR.pos[id]] + ')').join(' and ') + '.</p>';
  }
  function profile(m) {
    const link = CFG.links.member.replace('{id}', encodeURIComponent(m.id)).replace('{url}', m.url || '');
    return '<dl class="profile">' +
      ((m.committees || []).length ? '<div><dt>Committees</dt><dd>' + m.committees.map(esc).join('<br>') + '</dd></div>' : '') +
      ((m.office || []).length || m.phone ? '<div><dt>' + esc(CFG.officeLabel || CFG.capital + ' office') + '</dt><dd>' + (m.office || []).map(esc).join('<br>') + (m.phone ? ((m.office || []).length ? '<br>' : '') + '<a href="tel:' + esc(m.phone.replace(/\D/g, '')) + '">' + esc(m.phone) + '</a>' : '') + '</dd></div>' : '') +
      '<div class="links">' + (m.email ? '<a href="mailto:' + esc(m.email) + '">' + esc(m.email) + '</a>' : '') +
      (m.contact ? '<a href="' + esc(safeUrl(m.contact)) + '" target="_blank" rel="noopener">Email form ↗</a>' : '') + '<a href="' + esc(safeUrl(link)) + '" target="_blank" rel="noopener">' + esc((CFG.memberLink || {})[m.ch] || 'Official page') + ' ↗</a></div></dl>';
  }
  function historyHtml(m) {
    const hd = histData.get(areaOf(m));
    if (!hd) return '<p class="note" style="grid-column:1 / 4">Loading recent votes…</p>';
    const rows = (hd.members[m.id] || []).filter(([id]) => hd.votes[id]);
    if (!rows.length) return '<p class="note" style="grid-column:1 / 4">No recorded ' + (WARDS ? '' : 'floor ') + 'votes yet.</p>';
    return '<ul class="history">' + rows.slice(0, 25).map(([id, c]) => { const v = hd.votes[id];
      return '<li><button type="button" data-vote="' + id + '"><span class="d">' + apDate(v.date, false) + ' · </span>' + esc(v.blk && v.blk.length > 1 ? stepLabel(v) + ' · ' + label(v) : v.bill ? v.bill + ': ' + stepLabel(v) + ' · ' + v.title : sentence(v.q)) + '</button>' + badge(c, true) + '</li>'; }).join('') + '</ul>';
  }
  function card(m, expanded) {
    const role = m.role || (m.leader === 'h' ? 'Speaker of the House' : m.leader === 's' ? 'President of the Senate' : '');
    const future = m.since && m.since > TODAY;
    const meta = [PARTY[m.party] || m.party, WARDS ? seatName(m.d) : CFG.dnames ? distName(m.ch + m.d) : 'District ' + m.d, role, future ? 'Takes office ' + apDate(m.since) : (m.since_exact && m.since >= CFG.term.start.slice(0, 4) - 4 + '' ? 'In office since ' + apDate(m.since) : '')].filter(Boolean).join(' · ');
    const code = memberCode(m), open = expanded || S.open.has(m.id);
    let h = '<article class="member' + (open ? ' big' : '') + '">' + photo(m) +
      '<div><div class="m-name">' + esc(m.title || CFG.chambers[m.ch].short) + ' ' + esc(m.name) + '</div><div class="m-meta">' + esc(meta) + '</div>' +
      (m.photo && CFG.credit ? '<div class="m-credit">Photo: ' + esc(CFG.credit[m.ch]) + '</div>' : '') + '</div>' +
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
  // Separate layout (Virginia): one member per district; an address gives one House and one Senate district.
  function chamberBlock(ch, d, expanded) {
    const ms = CUR_MEM.filter(m => m.ch === ch && inArea(m.d, d)), fl = ch === 'h' ? floatersOver(d) : [];
    return '<div class="chamber-head"><h3>' + esc(chName(ch)) + '</h3><span>' + esc([distName(ch + d)].concat(fl.map(f => distName(ch + f))).join(' + ')) + '</span></div>' +
      (ms.length ? ms.map(m => card(m, expanded)).join('') : '<div class="vacant">' + esc(distName(ch + d)) + ' is vacant on the official list.</div>');
  }
  function districtSummary(ch, d) {
    if (!CUR || CUR.ch !== ch) return '';
    if (oldLines(CUR)) return '<p class="del-summary">The vote on the map (' + esc(chName(CUR.ch)) + ', ' + apDate(CUR.date) + ') was taken before ' + esc(chWord(ch)) +
      ' districts changed. The map shows the districts used then; the outline is today’s ' + esc(distName(ch + d)) + '. Point at the map to see who voted for that area.</p>';
    const ids = Object.keys(CUR.pos).filter(id => ch === 'h' ? inArea(dOf(id), d) : dOf(id) === d);
    // A district with more than one member (Vermont): each vote with the member's name.
    const many = ids.length > 1, who = id => many ? esc(nameOf(id)) + ' ' : '';
    const fl = ch === 'h' ? floatersOver(d) : [];
    return '<p class="del-summary">On the vote on the map (' + esc(chName(CUR.ch)) + ', ' + apDate(CUR.date, false) + '), ' +
      (fl.length ? 'the ' + esc(memberWord(ch)) + 's for ' + esc([distName(ch + d)].concat(fl.map(f => distName(ch + f))).join(' and ')) + ': '
        : esc(distName(ch + d)) + '’s ' + esc(memberWord(ch)) + (many ? 's' : '') + ': ') + (ids.map(id => who(id) + '<b>' + esc(WORD[CUR.pos[id]]) + '</b>').join(' · ') || 'no record') + '</p>';
  }
  function renderPanelSep() {
    const p = $('#panel');
    if (S.you) {
      const sen = CUR_MEM.find(m => m.ch === 's' && m.d === S.you.s), del = CUR_MEM.find(m => m.ch === 'h' && m.d === S.you.h);
      p.innerHTML = '<div class="kicker">Your lawmakers</div><h2>' + esc(distName('h' + S.you.h)) + ' · ' + esc(distName('s' + S.you.s)) + '</h2>' +
        '<p class="state-sub">' + esc((del || sen || {}).county || '') + '</p>' +
        '<p class="you-box">Your address is in <b>' + esc(distName('h' + S.you.h)) + '</b> and <b>' + esc(distName('s' + S.you.s)) + '</b>. ' +
        esc(CFG.name) + (/s$/.test(CFG.name) ? '’ ' : '’s ') + esc(chWord('h')) + ' and Senate districts are drawn separately' + (CFG.dnames ? '.' : ', so the two numbers differ.') + '</p>' +
        (CUR ? districtSummary(CUR.ch, S.you[CUR.ch]) : '') + chamberBlock('s', S.you.s, true) + chamberBlock('h', S.you.h, true);
      return;
    }
    if (!S.dist) {
      p.innerHTML = '<div class="kicker">Your lawmakers</div><h2>Pick a district</h2><p class="prompt">Enter your address above to see your ' + esc(memberWord('h')) +
        ' and your senator, or click a district on the map or choose one from the list.</p>';
      return;
    }
    const ch = S.dist[0], d = S.dist.slice(1), m0 = CUR_MEM.find(m => m.ch === ch && m.d === d);
    p.innerHTML = '<div class="kicker">' + esc(chName(ch)) + '</div><h2>' + esc(distName(S.dist)) + '</h2><p class="state-sub">' + esc((m0 || {}).county || '') + '</p>' +
      districtSummary(ch, d) + chamberBlock(ch, d, false) +
      '<p class="note">' + esc(chWord(ch === 'h' ? 's' : 'h')) + ' districts are drawn separately. Enter an address to see both your ' + esc(memberWord('h')) + ' and your senator.</p>';
  }
  // Wards layout (D.C.): a ward's Councilmember, plus the five members elected citywide.
  function renderPanelWards() {
    const p = $('#panel'), n = S.dist;
    if (!n) {
      p.innerHTML = '<div class="kicker">Your Councilmembers</div><h2>Pick a ward</h2><p class="prompt">Enter your address above, click a ward on the map, or choose one from the list. Every resident has six Councilmembers: one for the ward and five elected citywide.</p>';
      return;
    }
    const ward = CUR_MEM.filter(m => m.d === n), city = CUR_MEM.filter(m => m.d === 'AL').sort((a, b) => (b.leader ? 1 : 0) - (a.leader ? 1 : 0) || a.last.localeCompare(b.last));
    const mine = S.you === n;
    let h = '<div class="kicker">' + (mine ? 'Your Councilmembers' : 'Councilmembers') + '</div><h2>Ward ' + esc(n) + '</h2>';
    if (mine) h += '<p class="you-box">Your address is in <b>Ward ' + esc(n) + '</b>. You are represented by the Ward ' + esc(n) + ' Councilmember and by the five members elected citywide.</p>';
    if (CUR && CUR.ch in CFG.chambers) {
      const ids = Object.keys(CUR.pos).filter(id => dOf(id) === n);
      h += '<p class="del-summary">On the vote on the map (' + apDate(CUR.date, false) + '), Ward ' + esc(n) + '’s Councilmember: ' + (ids.map(id => '<b>' + esc(WORD[CUR.pos[id]]) + '</b>').join(' · ') || 'no record') + '</p>';
    }
    h += '<div class="chamber-head"><h3>Ward ' + esc(n) + '</h3><span>1 Councilmember</span></div>' + (ward.length ? ward.map(m => card(m, mine)).join('') : '<div class="vacant">The Ward ' + esc(n) + ' seat is vacant on the official list.</div>');
    h += '<div class="chamber-head"><h3>Elected citywide</h3><span>' + city.length + ' Councilmembers</span></div>' + city.map(m => card(m, false)).join('');
    p.innerHTML = h;
  }
  function renderPanel() {
    if (SEP) { renderPanelSep(); return; }
    if (WARDS) { renderPanelWards(); return; }
    const p = $('#panel'), n = S.dist;
    if (!n) {
      p.innerHTML = '<div class="kicker">Your lawmakers</div><h2>Pick a district</h2><p class="prompt">Enter your address above, click a district on the map, or choose one from the list to see its senator and ' + esc(memberWord('h')) + 's.</p>';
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
      h += '<p class="you-box">Your address is in <b>subdistrict ' + esc(mySub) + '</b>. District ' + esc(n) + '’s ' + esc(memberWord('h')) + 's are elected from ' + subsHere.length + ' subdistricts (' + subsHere.join(', ') + '). ' +
        (mine > 1 ? 'Your ' + mine + ' ' + esc(memberWord('h')) + 's are the ones elected from ' : 'Your ' + esc(memberWord('h')) + ' is the one elected from ') + esc(mySub) + '.</p>';
    } else if (mySub) h += '<p class="you-box">Your address is in District ' + esc(n) + '. The whole district elects ' + (perDistrict === 2 ? 'both ' : 'all ' + perDistrict + ' ') + esc(memberWord('h')) + 's.</p>';
    else if (split) h += '<p class="you-box">' + esc(CFG.chambers.h.member) + 's here are elected from subdistricts ' + subsHere.join(', ') + '. Enter an address to see which one is yours.</p>';
    if (CUR) {
      const t = {}; Object.keys(CUR.pos).filter(id => num(dOf(id)) === n).forEach(id => { const c = CUR.pos[id]; t[c] = (t[c] || 0) + 1; });
      const parts = ['Y', 'N', 'X', 'E', 'A'].filter(c => t[c]).map(c => '<b>' + t[c] + '</b> ' + WORD[c]);
      h += '<p class="del-summary">On the vote on the map (' + esc(chName(CUR.ch)) + ', ' + apDate(CUR.date, false) + '), District ' + esc(n) + '’s ' + (CUR.ch === 'h' ? esc(memberWord('h')) + 's' : 'senator') + ': ' + (parts.join(' · ') || 'no record') + '</p>';
    }
    h += '<div class="chamber-head"><h3>' + esc(CFG.chambers.s.name) + '</h3><span>1 senator</span></div>' + (sen.length ? sen.map(m => card(m, !!mySub)).join('') : '<div class="vacant">Vacant</div>');
    const mine = mySub && split ? dels.filter(m => m.d === mySub) : dels;
    const others = mySub && split ? dels.filter(m => m.d !== mySub) : [];
    h += '<div class="chamber-head"><h3>' + esc(CFG.chambers.h.name) + '</h3><span>' + (mySub && split ? 'Subdistrict ' + esc(mySub) + ' · ' : '') + mine.length + ' ' + esc(memberWord('h')) + (mine.length === 1 ? '' : 's') + '</span></div>';
    h += mine.map(m => card(m, !!mySub)).join('');
    if (dels.length < perDistrict) h += '<div class="vacant">' + (perDistrict - dels.length) + ' seat' + (perDistrict - dels.length > 1 ? 's' : '') + ' in District ' + esc(n) + ' ' + (perDistrict - dels.length > 1 ? 'are' : 'is') + ' vacant on the official list.</div>';
    if (others.length) h += '<details class="others"><summary>Other ' + esc(memberWord('h')) + 's in District ' + esc(n) + ' (' + others.length + ')</summary>' + others.map(m => card(m, false)).join('') + '</details>';
    h += electedBlock(n, mySub && split ? mySub : null);
    p.innerHTML = h;
  }
  async function selectDistrict(n, sub, scroll) {
    if (!n && !sub) return;
    S.dist = n || null; S.you = sub || null; S.open.clear();
    $('#dist-select').value = n || '';
    renderPanel(); paintMap(); syncHash();
    if (scroll) $('#panel').scrollIntoView({behavior: smooth(), block: 'start'});
    // Recent votes, from the file for each district shown (Virginia: "h78" and "s14"; Maryland: "42").
    let keys = SEP ? (sub ? ['s' + sub.s, 'h' + sub.h] : [n]) : WARDS ? [n, 'AL'] : [n];
    if (SEP) keys = keys.concat(...keys.filter(k => k[0] === 'h').map(k => floatersOver(k.slice(1)).map(f => 'h' + f)));
    const want = JSON.stringify([S.dist, S.you]);
    for (const k of keys) {
      try { histData.set(k, await once(histCache, k, 'data/history/' + k + '.json')); if (JSON.stringify([S.dist, S.you]) === want) renderPanel(); } catch (e) { /* recent votes are optional */ }
    }
  }

  // ---------------------------------------------------------------- vote list
  function inTopic(v, k) { return k === 'all' || (k === 'hl' ? !!v.hl : (v.topics || []).includes(k)); }
  function matchesSearch(v) {
    if (!S.q) return true;
    const hay = (label(v) + ' ' + v.bill + ' ' + v.cross + ' ' + v.q + ' ' + v.act + ' ' + v.title + ' ' + (v.now || '') + ' ' + (v.blk || []).join(' ')).toLowerCase().replace(/[.\s]+/g, ' ');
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
    $('#vote-list').innerHTML = (shown.length ? '' : '<li class="empty">' + (INDEX.length ? 'No votes match these filters.' : 'No floor votes yet this term. ' + (CFG.late ? esc(CFG.late) : 'They appear here the morning after each one.')) + '</li>') + shown.map(v => {
      const sel = v.id === S.vote;
      return '<li class="vote-row' + (sel ? ' is-selected' : '') + '"><button type="button" class="vote-btn" data-vote="' + v.id + '" aria-pressed="' + sel + '">' +
        '<div class="v-top"><span class="chamber ' + v.ch + '">' + esc(CFG.chambers[v.ch].tag || chWord(v.ch)) + '</span><span>' + apDate(v.date) + '</span>' +
        (v.hl ? '<span class="star">★ Highlight</span>' : '') + (v.topics || []).map(k => TOPIC_NAME[k] ? '<span class="tag">' + esc(TOPIC_NAME[k]) + '</span>' : '').join('') +
        (sel ? '<span class="onmap">● On the map</span>' : '') + '</div>' +
        '<div class="v-title">' + esc(label(v)) + '</div><div class="v-q">' + esc(stepLabel(v)) + '</div></button>' +
        '<div class="v-foot"><span><b style="color:var(--ink)">' + resultLine(v) + '</b>' + others(v) + '</span>' +
        '<a href="' + esc(safeUrl(v.src)) + '" target="_blank" rel="noopener">Official tally ↗</a></div></li>';
    }).join('');
    $('#list-more').innerHTML = list.length > S.shown ? '<button type="button" class="btn btn-ghost" data-more-votes>Show more (' + fmt(list.length - S.shown) + ' left)</button>' : '';
    $('#list-more').hidden = list.length <= S.shown;
  }

  // ---------------------------------------------------------------- selection & hash
  async function selectVote(id) {
    if (!BYID[id]) return;
    S.vote = id;
    if (SEP && BYID[id].ch !== S.layer) { CUR = null; setLayer(BYID[id].ch); }   // show the vote's chamber's districts
    else if (SEP && layerKey() !== drawn) { CUR = null; drawMap(); setZoom(S.zoom); }          // from today's districts to an earlier vote's, or back
    renderMapShows(); renderVotes(); renderHighlights(); syncHash();
    try { const v = await once(voteCache, id, 'data/votes/' + id + '.json'); if (S.vote !== id) return; CUR = v; }
    catch (e) { if (S.vote === id) $('#map-shows').insertAdjacentHTML('beforeend', '<p class="notice">This vote’s details could not be loaded. Please try again.</p>'); return; }
    paintMap(); renderMapShows(); renderPanel();
  }
  function smooth() { return matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'; }
  function showMap() { const r = $('#map-box').getBoundingClientRect(); if (r.top < 0 || r.bottom > window.innerHeight) $('#map-card').scrollIntoView({behavior: smooth(), block: 'start'}); }
  // Links: Maryland "#42A/2026rs-h-62" (subdistrict or district, then a vote); Virginia "#h78-s14/…"
  // (an address's two districts) or "#h78" / "#s14" (one district).
  function syncHash() {
    // D.C.: "#6" is the reader's own ward (from an address); "#w6" a ward picked on the map or list.
    const place = SEP ? (S.you ? 'h' + S.you.h + '-s' + S.you.s : S.dist || '') : WARDS ? (S.you || (S.dist ? 'w' + S.dist : '')) : (S.you || S.dist || '');
    history.replaceState(null, '', '#' + place + (S.vote ? '/' + S.vote : ''));
  }
  function readHash() {
    const [a, id] = decodeURIComponent(location.hash.slice(1)).split('/');
    if (SEP) {
      const L = GEO.layers, m = (a || '').toLowerCase().match(/^h0*(\d+)-s0*(\d+)$/), one = (a || '').toLowerCase().match(/^([hs])0*(\d+)$/);
      if (m && L.h[m[1]] && L.s[m[2]]) return {you: {h: m[1], s: m[2]}, n: null, id: id || null};
      if (one && L[one[1]][one[2]]) return {you: null, n: one[1] + one[2], id: id || null};
      // Named districts (Massachusetts): "#h10th Bristol" (one district) or "#h10th Bristol-sBristol and Norfolk" (an address's two).
      const t = a || '';
      if (/^[hs]./.test(t) && L[t[0]][t.slice(1)]) return {you: null, n: t, id: id || null};
      for (let i = t.indexOf('-s'); t[0] === 'h' && i > 1; i = t.indexOf('-s', i + 1))
        if (L.h[t.slice(1, i)] && L.s[t.slice(i + 2)]) return {you: {h: t.slice(1, i), s: t.slice(i + 2)}, n: null, id: id || null};
      return {you: null, n: null, id: id || null};
    }
    if (WARDS && /^w\d$/i.test(a || '')) return {sd: null, n: SUBS.includes(a.slice(1)) ? a.slice(1) : null, id: id || null};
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
    const q = f => '?geometry=' + lon + ',' + lat + '&geometryType=esriGeometryPoint&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=' + f + '&returnGeometry=false&f=json';
    const pick = (d, f) => { const x = (d.features || [])[0]; return x ? String(x.attributes[f]).replace(/^0+/, '') : null; };
    if (SEP) {   // one layer per chamber, from a nationwide service: only this state's districts count
      const L = CFG.districtLayer, w = L.where ? '&where=' + encodeURIComponent(L.where) : '';
      const [h, s] = await Promise.all([getJSON(L.h + q(L.field) + w), getJSON(L.s + q(L.field) + w)]);
      const r = {h: pick(h, L.field), s: pick(s, L.field)};
      return r.h && r.s && GEO.layers.h[r.h] && GEO.layers.s[r.s] ? r : null;
    }
    // A nationwide layer (New Jersey) names its state in "where", so a point outside the state finds nothing.
    const L = CFG.districtLayer, url = typeof L === 'string' ? L : L.url, field = typeof L === 'string' ? 'DISTRICT' : L.field;
    const r = pick(await getJSON(url + q(field) + (L.where ? '&where=' + encodeURIComponent(L.where) : '')), field);
    return r && SUBS.includes(r) ? r : WARDS ? null : r;
  }
  async function stateGeocoder(addr) {
    if (!CFG.geocoder) return null;          // no backup geocoder for this state
    const d = await getJSON(CFG.geocoder + '?SingleLine=' + encodeURIComponent(addr) + '&outSR=4326&maxLocations=1&f=json');
    const c = (d.candidates || [])[0];
    if (!c || c.score < 85) return null;
    return {where: c.address, sd: await districtAt(c.location.x, c.location.y)};
  }
  function showFound(sd, where) {
    if (SEP) {
      status.textContent = (where ? 'Matched: ' + where + '. ' : '') + distName('h' + sd.h) + ' and ' + distName('s' + sd.s) + '.';
      setZoom(zoomFor(sd[S.layer]));
      selectDistrict(null, sd, true);
      return;
    }
    if (WARDS) {
      status.textContent = (where ? 'Matched: ' + where + '. ' : '') + 'Ward ' + sd + '.';
      selectDistrict(sd, sd, true);
      return;
    }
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
        const b = x => String(x.BASENAME).replace(/^0+/, '');
        if (SEP && up && lo && GEO.layers.h[b(lo)] && GEO.layers.s[b(up)]) { showFound({h: b(lo), s: b(up)}, m.matchedAddress); return; }
        if (!SEP && (up || lo)) { showFound(b(lo || up), m.matchedAddress); return; }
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
    const ly = t.closest('[data-layer]'); if (ly) { setLayer(ly.dataset.layer); renderPanel(); return; }
    if (t.closest('[data-jump]')) { const row = document.querySelector('.vote-row.is-selected'); (row || $('#votes-card')).scrollIntoView({behavior: smooth(), block: row ? 'center' : 'start'}); return; }
    const tg = t.closest('[data-toggle]');
    if (tg) { const id = tg.dataset.toggle; S.open.has(id) ? S.open.delete(id) : S.open.add(id); renderPanel(); const b = document.querySelector('[data-toggle="' + id + '"]'); if (b) b.focus(); return; }
    const cb = t.closest('[data-chamber]');
    if (cb) { S.ch = cb.dataset.chamber; S.shown = PAGE; document.querySelectorAll('[data-chamber]').forEach(b => b.setAttribute('aria-pressed', b === cb)); renderVotes(); return; }
    const tb = t.closest('[data-topic]'); if (tb) { S.topic = tb.dataset.topic; S.shown = PAGE; renderTopics(); renderVotes(); return; }
    const mb = t.closest('[data-more]'); if (mb) { const ol = mb.previousElementSibling; ol.classList.toggle('open'); mb.textContent = ol.classList.contains('open') ? 'Show fewer' : 'Show all ' + ol.children.length + ' votes'; return; }
    if (t.closest('[data-more-votes]')) { S.shown += PAGE; renderVotes(); }
  });
  $('#dist-select').addEventListener('change', e => {
    const v = e.target.value; if (!v) return;
    if (SEP) setLayer(v[0]);          // show the chosen district's chamber's map
    setZoom(0); selectDistrict(v, null, true);
  });
  let timer;
  $('#vote-search').addEventListener('input', e => { clearTimeout(timer); timer = setTimeout(() => { S.q = e.target.value.trim(); S.shown = PAGE; renderVotes(); }, 200); });
  window.addEventListener('resize', () => { clearTimeout(timer); timer = setTimeout(paintMap, 150); });

  // ---------------------------------------------------------------- about
  function renderAbout() {
    // Each state's wording comes from its data connection (pipeline/state_<st>.py, CONFIG["about"]).
    const A = CFG.about || {};
    const labelled = CFG.held.some(h => h.label);
    const held = CFG.held.length ? '<dt>' + (labelled ? 'Votes not shown yet' : 'Tallies not shown yet') + '</dt><dd>' +
      (labelled ? 'These official records could not be shown member by member and are left out until they can be checked: '
        : 'These official tallies could not be read automatically (for example, scanned copies) and are left out until they can be checked: ') +
      CFG.held.slice(0, 60).map(h => '<a href="' + esc(safeUrl(h.url)) + '" target="_blank" rel="noopener">' + esc(h.label || chName(h.ch) + ' tally ' + h.seq) + '</a>' + (h.label && h.why ? ': ' + esc(h.why.split(': ').pop()) : '')).join(labelled ? '; ' : ', ') + (CFG.held.length > 60 ? ', and ' + (CFG.held.length - 60) + ' more' : '') + '.</dd>' : '';
    $('#about').innerHTML = '<dl><dt>Sources</dt><dd>' + (A.sources || '') + '</dd>' +
      '<dt>' + esc(A.districts_title || 'Districts') + '</dt><dd>' + (A.districts || '') + '</dd>' +
      '<dt>How highlights work</dt><dd>Editor’s highlights are chosen by Res Plebis editors and may include a summary by our staff. Watchlist items are added automatically when a bill’s official subjects or title match a topic we follow, and carry no commentary.</dd></dl>' +
      '<dl><dt>What the terms mean</dt><dd>' + (A.terms || '') + '</dd>' +
      '<dt>What is listed</dt><dd>' + (A.listed || '') + '</dd>' + held +
      '<dt>What this page does not do</dt><dd>It reports votes as recorded. It does not score, rate or rank lawmakers. ' + (A.who || '') + '</dd>' +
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
    SEP = CFG.layout === 'separate' && !!GEO.layers;
    WARDS = CFG.layout === 'wards';
    if (Object.keys(CFG.chambers).length < 2) $('#seg-h').parentElement.hidden = true;   // one chamber: no House/Senate filter
    Object.assign(WORD, CFG.words || {});
    SUBS = SEP ? [] : Object.keys(GEO.d);
    ZOOMS = [['All ' + CFG.name, null]].concat(CFG.zooms);
    TOPICS.forEach(t => { TOPIC_NAME[t.id] = t.name; });
    HL.editor.concat(HL.watch).forEach(c => { HL_BY_ID[c.id] = c; });
    INDEX.forEach(v => { BYID[v.id] = v; });
    const upd = [];
    if (CFG.latestVote) upd.push('Latest vote ' + apDate(CFG.latestVote));
    if (CFG.lastChecked) upd.push('Checked ' + apDate(new Date(CFG.lastChecked).toLocaleDateString('en-CA', {timeZone: 'America/New_York'})));
    $('#updated').textContent = 'Official records from the ' + CFG.body + ' · ' + (CFG.fresh || 'Updated daily') + (upd.length ? ' · ' + upd.join(' · ') : '');
    if (CFG.chambers.h) $('#seg-h').textContent = CFG.chambers.h.name.replace(/^House of Delegates$/, 'House');
    let notes = '';
    if (CFG.transition) notes += '<p class="transition"><b>New legislature.</b> Members elected ' + apDate(CFG.term.election) + ' take office when the session opens <b>' + apDate(CFG.term.start) + '</b>. Until then this page shows the members serving now' + (CFG.elected ? ', and each district lists who was elected.' : '. Each district will list who was elected once the results are official.') + '</p>';
    if (!INDEX.length) notes += CFG.transition || CFG.term.start > TODAY
      ? '<p class="transition"><b>No floor votes yet this term.</b> The ' + apDate(CFG.term.start).replace(/, \d{4}$/, '') + ' session opening starts the record. ' + (CFG.late ? esc(CFG.late) : 'Each vote appears here the morning after it happens.') + '</p>'
      : '<p class="transition"><b>No recorded votes yet.</b> ' + (CFG.late ? esc(CFG.late) : 'Each vote appears here the morning after it happens.') + '</p>';
    if (CFG.notice) notes += '<p class="transition">' + esc(CFG.notice) + '</p>';
    $('#notice').innerHTML = notes;
    const byNum = (a, b) => +a - +b;
    $('#dist-select').innerHTML = '<option value="">Choose a ' + (WARDS ? 'ward' : 'district') + '…</option>' + (SEP
      ? ['h', 's'].map(ch => '<optgroup label="' + esc(chName(ch)) + '">' + Object.keys(GEO.layers[ch]).sort(CFG.dnames ? (a, b) => sortName(ch + a).localeCompare(sortName(ch + b), 'en', {numeric: true}) : byNum).map(n => '<option value="' + ch + n + '">' + esc(distName(ch + n)) + '</option>').join('') + '</optgroup>').join('')
      : Array.from({length: CFG.districts}, (_, i) => String(i + 1)).map(n => {
        const ss = SUBS.filter(sd => num(sd) === n); return '<option value="' + n + '">' + (WARDS ? 'Ward ' : 'District ') + n + (ss.length > 1 ? ' (' + ss.join(', ') + ')' : '') + '</option>'; }).join(''));
    renderAbout();
    const hash = readHash();
    const firstCard = HL.editor.concat(HL.watch).find(c => c.steps.some(id => BYID[id]));
    S.vote = (hash.id && BYID[hash.id]) ? hash.id : firstCard ? newestId(firstCard.steps.filter(id => BYID[id])) : (INDEX[0] && INDEX[0].id) || null;
    // A link to one Senate (or House) district opens that chamber's map, with its latest vote unless the link names one.
    if (SEP && hash.n && !(hash.id && BYID[hash.id])) { const v = INDEX.find(x => x.ch === hash.n[0]); if (v) S.vote = v.id; }
    if (SEP && S.vote) S.layer = BYID[S.vote].ch;
    drawMap(); bindMap();
    setZoom(hash.sd ? zoomFor(hash.sd) : SEP && hash.you ? zoomFor(hash.you[S.layer]) : 0);
    renderHighlights(); renderTopics(); renderVotes(); renderMapShows(); renderPanel();
    if (S.vote) selectVote(S.vote);
    if (SEP && hash.n) setLayer(hash.n[0]);
    if (hash.n || hash.you) selectDistrict(hash.n, SEP ? hash.you : hash.sd, false);
  }
  init();
})();

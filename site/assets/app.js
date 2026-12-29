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
    nv:  {label:'D.C. and territories: no vote', fill:'#F7F5F0', ink:'#8A8178'}
  };
  const VOTE_WORD = {Y:'Yea', N:'Nay', P:'Present', X:'Not voting', O:'Not in office', V:'Vacant'};
  const VOTE_ICON = {Y:'✓ ', N:'✕ '};
  const MON = ['Jan.','Feb.','March','April','May','June','July','Aug.','Sept.','Oct.','Nov.','Dec.'];
  const PAGE = 40;
  // House district map: how the member holding each seat voted; V = seat vacant that day.
  const SEAT = {Y:{fill:'#01665E', ink:'#FFFFFF'}, N:{fill:'#8C510A', ink:'#FFFFFF'}, P:{fill:'#C9A96E', ink:'#2B2210'}, X:{fill:'#CFC8BC', ink:'#2A2420'}, V:{fill:'url(#hatch)', ink:'#5D554E'}};
  const SEAT_WORD = {Y:'Yea', N:'Nay', P:'Present', X:'Not voting', V:'Vacant'};
  // Census address lookup and district layers for each Congress's lines (vintage = geocoder, tiger = TIGERweb map service).
  const LINES = {119: {geocoder: 'ACS2025_Current', tiger: 'tigerWMS_ACS2025'}, 120: {geocoder: 'Current_Current', tiger: 'tigerWMS_Current'}};
  const VB0 = [0, 0, 975, 610];

  // ---------------------------------------------------------------- state
  const S = {state: null, dist: null, distC: null, mine: null, view: 'd', vote: null, chamber: 'all', topic: 'all', q: '', shown: PAGE, all: false, open: new Set()};
  let META = {}, MEMBERS = [], TOPICS = [], TOPIC_NAME = {}, HL = {editor: [], watch: []}, HL_BY_ID = {};
  let INDEX = [], BYID = {}, CUR = null, paths = {}, OPEN_STATES = {};
  const voteCache = new Map(), stateCache = new Map(), stateData = new Map(), cdCache = new Map(), cdState = new Map();
  const Z = {c: null, map: null, zoom: null, close: false, vb: [0, 0, 975, 610], detail: new Set(), anim: 0, rezoom: null, missing: null};   // district map view
  const MEMBY = {};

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
  function storeSet(k, v) { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch (e) { /* private mode */ } }

  // ---------------------------------------------------------------- vote labels
  function shortResult(m) { const r = (m.result || '').match(/(Agreed to|Passed|Rejected|Confirmed|Failed|Not Agreed to|Sustained|Not Sustained|Guilty|Not Guilty)$/i); return r ? r[1] : m.result; }
  function stepLabel(m) {
    if (/overriding the veto|objections of the president/i.test(m.q || '')) return 'Vote to override the president’s veto';
    if (m.ch === 's' && m.vt) {
      const head = (m.amdt ? m.vt.replace(/\.$/, '') : m.vt.split(';')[0]).trim();
      if (!bareMeasure(m) && !/, as amended$/i.test(head)) return head;
    }
    if (m.ch === 'h' && m.amdt) return 'Amendment (' + m.amdt + ')' + (m.amdtText ? ': ' + m.amdtText : '');
    const q = (m.q || '').replace(/^On (the )?/i, '');
    const s = q.charAt(0).toUpperCase() + q.slice(1).toLowerCase().replace(/\b(senate|house)\b/g, w => w.charAt(0).toUpperCase() + w.slice(1));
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
  // A vote's name on a card. When the card follows more than one measure, the name says which one it was on.
  function cardStepLabel(m, several) {
    const rule = m.ch === 'h' && /^providing for (the )?consideration/i.test(m.title || '') && /agreeing to the resolution/i.test(m.q || '');
    const text = rule ? 'Rule for debate' : stepLabel(m), squash = s => s.replace(/[\s.]/g, '').toLowerCase();
    return text + (several && m.legis && !squash(text).includes(squash(m.legis)) ? ' (' + m.legis + ')' : '');
  }
  function stepsHtml(card) {
    const steps = card.steps.filter(id => BYID[id]);
    const several = new Set(steps.map(id => BYID[id].legis)).size > 1;
    const quiet = card.quiet || [];   // chambers that passed the measure without a roll call vote
    const first = ch => firstDate(steps, ch) || (quiet.find(q => q.ch === ch) || {}).date || '';
    const chambers = ['h', 's'].filter(ch => steps.some(id => BYID[id].ch === ch) || quiet.some(q => q.ch === ch))
      .sort((a, b) => first(a).localeCompare(first(b)));
    let h = '';
    for (const ch of chambers) {
      const list = steps.filter(id => BYID[id].ch === ch);
      const long = list.length > 3;
      h += '<div class="ch-label">' + CHN[ch] + '</div>';
      if (list.length) h += '<ol class="steps' + (long ? ' long' : '') + '">' + list.map(id => {
        const m = BYID[id];
        return '<li class="' + (id === S.vote ? 'on' : '') + '"><span class="d">' + apDate(m.date, false) + '</span>' +
          '<button type="button" class="step" data-vote="' + id + '" title="Show on the map">' + esc(cardStepLabel(m, several)) + '</button>' +
          '<span class="res"><b>' + esc(shortResult(m)) + '</b> ' + m.tot[0] + '–' + m.tot[1] + '</span></li>';
      }).join('') + '</ol>' + (long ? '<button type="button" class="linkish more-steps" data-more>Show all ' + list.length + ' ' + CHN[ch] + ' votes</button>' : '');
      const am = (card.amdts || {})[ch];   // a long card counts its amendment votes instead of listing them
      if (am) h += '<p class="hl-amdts">Plus ' + am + ' ' + CHN[ch] + (am === 1 ? ' vote' : ' votes') + ' on amendments, listed under All votes.</p>';
      const q = quiet.find(x => x.ch === ch);
      if (q) h += '<p class="pending">Passed ' + apDate(q.date, false) + (q.how ? ' ' + esc(q.how) : '') + ', with no roll call vote, so there is no record of how each ' +
        (ch === 's' ? 'senator' : 'representative') + ' voted.</p>';
    }
    if (card.waiting) {
      h += '<div class="ch-label">' + CHN[card.waiting] + '</div><p class="pending">No vote yet. ' + CHN[card.waiting] +
        ' votes on this measure will appear here automatically the morning after they happen.</p>';
    }
    if (card.ended) {
      h += '<div class="ch-label">' + CHN[card.ended.ch] + '</div><p class="pending">No vote. The ' + ordinal(card.ended.congress) + ' Congress ended on ' + apDate(card.ended.date, true) +
        ', without a ' + CHN[card.ended.ch] + ' vote on this measure.</p>';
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
    // This week's top set leads the page; the other highlights sit under "More highlights".
    const top = HL.top || HL.editor.length;
    const cards = HL.editor.map((c, i) => {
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
    });
    $('#highlights').innerHTML = cards.slice(0, top).join('');
    $('#hl-more').hidden = cards.length <= top;
    $('#hl-more-n').textContent = '(' + (cards.length - top) + ')';
    $('#highlights-more').innerHTML = cards.slice(top).join('');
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
    let html = '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#F1EDE5"/><line x1="0" y1="0" x2="0" y2="6" stroke="#CFC8BC" stroke-width="2"/></pattern></defs><g id="dist"></g><g id="stg">';
    let labels = '<g id="stlab">';
    for (const f of decodeTopo(atlas, 'states')) {
      const st = FIPS[f.id]; if (!st) continue;
      paths[st] = f.d;
      html += '<path class="st" data-st="' + st + '" d="' + f.d + '"><title>' + NAMES[st] + '</title></path>';
      if (!SMALL.includes(st)) { const o = OFF[st] || [0, 0]; labels += '<text data-lab="' + st + '" x="' + (f.c[0] + o[0]).toFixed(1) + '" y="' + (f.c[1] + o[1]).toFixed(1) + '">' + st + '</text>'; }
    }
    svg.innerHTML = html + '</g>' + labels + '</g><g id="dlab"></g><path class="hover-outline" id="hover-outline" d=""></path><path class="mine-outline" id="mine-outline" d=""></path><path class="sel-outline" id="sel-outline" d=""></path>';
    const tip = $('#tip'), box = $('#map-box'), hov = $('#hover-outline');
    svg.addEventListener('click', e => {
      const c = e.target.closest('.cd'); if (c) { selectDistrict(c.dataset.k, 'map'); return; }
      const p = e.target.closest('.st'); if (p) { selectState(p.dataset.st, true); return; }
      if (Z.zoom) zoomTo(null);
    });
    svg.addEventListener('pointermove', e => {
      const c = e.target.closest('.cd'), p = c ? null : e.target.closest('.st');
      if ((!c && !p) || e.pointerType === 'touch') { tip.classList.remove('on'); hov.setAttribute('d', ''); return; }
      if (c) { hov.setAttribute('d', c.getAttribute('d')); tip.innerHTML = distTip(c.dataset.k); }
      else if (dview() && p.dataset.st === 'DC' && CUR.seats['DC-0']) { hov.setAttribute('d', paths.DC); tip.innerHTML = distTip('DC-0'); }
      else { const st = p.dataset.st; hov.setAttribute('d', paths[st]); tip.innerHTML = tipHtml(st); }
      const r = box.getBoundingClientRect();
      let x = e.clientX - r.left + 14; const y = e.clientY - r.top + 14;
      if (x + 230 > r.width) x = e.clientX - r.left - 230;
      tip.style.left = x + 'px'; tip.style.top = y + 'px'; tip.classList.add('on');
    });
    svg.addEventListener('pointerleave', () => { tip.classList.remove('on'); hov.setAttribute('d', ''); });
  }
  function counts(st) { return (CUR && CUR.bystate && CUR.bystate[st]) || [0, 0, 0, 0]; }
  // Delegates (and Puerto Rico's resident commissioner) vote only on some amendments, in the Committee of the Whole.
  function delegateVoted(st) { return !!CUR && CUR.ch === 'h' && counts(st).some(n => n > 0); }
  const DELEGATE_RULE = 'Delegates can vote on amendments in the Committee of the Whole House, but not on passing bills or on other votes of the full House, so they appear only in some amendment roll calls.';
  function binOf(st) {
    if (NONVOTING.has(st) && !delegateVoted(st)) return 'nv';
    const t = counts(st), k = t[0] + t[1];
    if (!k) return 'none';
    const s = t[0] / k;
    return s === 1 ? 'ya' : s >= 0.6 ? 'ym' : s > 0.4 ? 'sp' : s > 0 ? 'nm' : 'na';
  }
  function tipHtml(st) {
    if (!CUR) return '<b>' + NAMES[st] + '</b>';
    if (NONVOTING.has(st) && !delegateVoted(st)) return '<b>' + NAMES[st] + '</b><span class="muted">' + (CUR.ch === 's' ? 'No senators' : 'No vote on this roll call') + '</span>';
    const t = counts(st);
    const parts = [['Yea', t[0]], ['Nay', t[1]], ['Present', t[2]], ['Not voting', t[3]]].filter(p => p[1]).map(p => p[1] + ' ' + p[0]);
    return '<b>' + NAMES[st] + '</b><span class="muted">' + (CUR.ch !== 'h' ? 'Senators' : !NONVOTING.has(st) ? 'House members' : st === 'PR' ? 'Resident commissioner' : 'Delegate') + ':</span> ' + (parts.join(' · ') || 'no record');
  }
  function paintMap() {
    const svg = $('#map'), dv = dview();
    svg.classList.toggle('loading', !CUR);
    svg.classList.toggle('dview', dv);
    svg.querySelectorAll('.st').forEach(p => p.setAttribute('fill', BIN[binOf(p.dataset.st)].fill));
    svg.querySelectorAll('#stlab text').forEach(t => t.setAttribute('fill', BIN[binOf(t.dataset.lab)].ink));
    if (dv) {
      paintDistricts();
      if (Z.rezoom) { const st = Z.rezoom; Z.rezoom = null; zoomTo(st, S.dist); }
    } else {
      if (Z.zoom || Z.vb.some((v, i) => v !== VB0[i])) {
        Z.anim++; Z.zoom = null; Z.close = false; Z.vb = VB0.slice(); svg.setAttribute('viewBox', VB0.join(' '));
        $('#zoom-all').hidden = true; $('#zoom-st').hidden = true;
      }
      $('#dlab').innerHTML = ''; $('#mine-outline').setAttribute('d', '');
      const so = $('#sel-outline'); if (so) so.setAttribute('d', (S.state && paths[S.state]) || '');
    }
    renderViewRow(); renderChips(); renderLegend(); renderMapTable();
  }
  function renderChips() {
    $('#chips').innerHTML = SMALL.concat(TERR).map(st => { const b = BIN[binOf(st)];
      return '<button type="button" class="chip-st" data-st="' + st + '" aria-pressed="' + (S.state === st) + '" style="--f:' + (b.chip || b.fill) + ';--i:' + b.ink + '" title="' + NAMES[st] + '">' + st + '</button>'; }).join('');
  }
  function renderLegend() {
    if (dview()) {
      const n = {Y: 0, N: 0, P: 0, X: 0, V: 0}; let other = 0;
      Object.keys(Z.map.d).forEach(k => { const c = seatCode(k); if (c in n) n[c]++; else other++; });
      $('#legend').innerHTML = ['Y', 'N', 'P', 'X', 'V'].filter(c => n[c] || c === 'Y' || c === 'N').map(c => '<span><span class="sw" style="background:' +
        (c === 'V' ? 'repeating-linear-gradient(45deg,#F1EDE5 0 3px,#CFC8BC 3px 5px)' : SEAT[c].fill) + '"></span>' + (c === 'V' ? 'Vacant seat' : SEAT_WORD[c]) + ' <b>' + n[c] + '</b></span>').join('') +
        (other ? '<span><span class="sw" style="background:#ECEAE6"></span>Other <b>' + other + '</b></span>' : '') +
        (CUR.seats['DC-0'] ? '' : '<span><span class="sw" style="background:' + BIN.nv.fill + '"></span>D.C.: no vote</span>');
      $('#legend-note').textContent = 'Each district is shaded by how the member who held the seat that day voted. Click a district to zoom in.';
      return;
    }
    $('#legend-note').textContent = 'Shading shows how each state’s members voted, counting only Yea and Nay votes.';
    $('#legend').innerHTML = ['ya','ym','sp','nm','na','none','nv'].map(k => '<span><span class="sw" style="background:' +
      (k === 'none' ? 'repeating-linear-gradient(45deg,#F1EDE5 0 3px,#CFC8BC 3px 5px)' : BIN[k].fill) + '"></span>' + BIN[k].label + '</span>').join('');
  }
  function renderMapTable() {
    if (!CUR) { $('#map-table').innerHTML = ''; return; }
    if (dview()) {
      const keys = Object.keys(Z.map.d).filter(k => !Z.zoom || dParts(k)[0] === Z.zoom)
        .sort((a, b) => NAMES[dParts(a)[0]].localeCompare(NAMES[dParts(b)[0]]) || dParts(a)[1] - dParts(b)[1]);
      $('#table-sum').textContent = 'View this map as a table' + (Z.zoom ? ' (' + NAMES[Z.zoom] + ')' : ' (all ' + keys.length + ' districts)');
      $('#map-table').innerHTML = '<table><thead><tr><th scope="col">District</th><th scope="col" style="text-align:left">Member that day</th><th scope="col">Vote</th></tr></thead><tbody>' +
        keys.map(k => { const h = holder(k);
          return '<tr><td>' + esc(dName(k, true)) + '</td><td style="text-align:left">' + (h ? esc(h.m.name) + (h.m.party ? ' (' + esc(h.m.party) + ')' : '') : '<i>Vacant</i>') +
            '</td><td>' + esc(h ? seatWord(h.code) : 'Vacant') + '</td></tr>'; }).join('') + '</tbody></table>';
      return;
    }
    $('#table-sum').textContent = 'View this map as a table';
    const sts = Object.keys(NAMES).filter(st => !(CUR.ch === 's' && NONVOTING.has(st))).sort((a, b) => NAMES[a].localeCompare(NAMES[b]));
    $('#map-table').innerHTML = '<table><thead><tr><th scope="col">State</th><th scope="col">Yea</th><th scope="col">Nay</th><th scope="col">Present</th><th scope="col">Not voting</th></tr></thead><tbody>' +
      sts.map(st => NONVOTING.has(st) && !delegateVoted(st) ? '<tr><td>' + NAMES[st] + '</td><td colspan="4">No vote</td></tr>'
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

  // ---------------------------------------------------------------- House district map
  // House votes can be shown district by district: each district shaded by how the member who held
  // the seat that day voted (CUR.seats, written by build.py). Lines come from the Census Bureau, one
  // set per Congress (assets/maps/cd<N>.json, sharper per-state files in assets/maps/cd<N>/<ST>.json).
  const dParts = k => { const i = k.lastIndexOf('-'); return [k.slice(0, i), +k.slice(i + 1)]; };
  const dName = (k, withState) => { const [st, d] = dParts(k); return (withState ? NAMES[st] + ' · ' : '') + (NONVOTING.has(st) ? (st === 'PR' ? 'Resident commissioner' : 'Delegate') : d === 0 ? 'At-large district' : 'District ' + d); };
  const validDist = k => { const m = /^([A-Z]{2})-(\d{1,2})$/.exec(k || ''), n = m && SEATS[m[1]], d = m && +m[2];
    return !!n && (n === 1 ? d === 0 : d >= 1 && d <= n); };
  const distKeys = st => (SEATS[st] === 1 ? [st + '-0'] : Array.from({length: SEATS[st] || 0}, (_, i) => st + '-' + (i + 1)));
  const ordinal = n => n + (n % 100 > 10 && n % 100 < 14 ? 'th' : ({1: 'st', 2: 'nd', 3: 'rd'}[n % 10] || 'th'));
  const congressStart = c => 1789 + 2 * (c - 1);
  function congressOn(day) { const y = day.getFullYear(); return Math.floor((y - 1789) / 2) + 1 - (y % 2 === 1 && day.getMonth() === 0 && day.getDate() < 3 ? 1 : 0); }
  const dview = () => S.view === 'd' && !!(CUR && CUR.ch === 'h' && CUR.seats && Z.map && Z.c === CUR.c);
  function holder(k) {   // who held seat k on the vote on the map, and how they voted
    const s = CUR && CUR.seats && CUR.seats[k]; if (!s) return null;
    const cur = MEMBY[s[0]];
    if (cur && cur.ch === 'h') return {m: cur, code: s[1]};
    if (cur) return {m: {id: s[0], name: cur.name, party: cur.party, st: dParts(k)[0], ch: 'h', former: true, now: 'Now a U.S. senator'}, code: s[1]};
    const f = (CUR.former || []).find(x => x[0] === s[0]);
    return {m: {id: s[0], name: f ? f[4] : s[0], party: f ? f[2] : '', st: dParts(k)[0], ch: 'h', former: true}, code: s[1]};
  }
  const seatCode = k => { const h = holder(k); return h ? h.code : 'V'; };
  const seatStyle = c => SEAT[c] || {fill: '#ECEAE6', ink: '#2A2420'};
  const seatWord = c => SEAT_WORD[c] || 'Voted for ' + c;
  const pathOf = k => { const p = k && document.querySelector('#dist .cd[data-k="' + k + '"]'); return p ? p.getAttribute('d') : ''; };

  function drawDistricts() {
    const groups = {};
    Object.keys(Z.map.d).forEach(k => { const st = dParts(k)[0]; (groups[st] = groups[st] || []).push(k); });
    $('#dist').innerHTML = Object.keys(groups).map(st => '<g data-g="' + st + '">' +
      groups[st].map(k => '<path class="cd" data-k="' + k + '" d="' + Z.map.d[k] + '"></path>').join('') + '</g>').join('');
    Z.detail = new Set();
  }
  async function loadDistrictMap(c) {
    if (Z.c === c && Z.map) return true;
    let map;
    try { map = await once(cdCache, c, 'assets/maps/cd' + c + '.json'); } catch (e) { Z.missing = c; return false; }
    if (!CUR || CUR.c !== c) return false;   // the reader has moved on to a vote from another Congress
    if (Z.c !== c) {
      const keep = Z.zoom;
      Z.c = c; Z.map = map; Z.zoom = null; Z.close = false; Z.vb = VB0.slice();
      $('#map').setAttribute('viewBox', VB0.join(' '));
      drawDistricts();
      if (keep) Z.rezoom = keep;
    }
    return true;
  }
  async function loadDetail(st) {   // sharper lines for the state in view
    const c = Z.c; if (!c || Z.detail.has(st)) return;
    try {
      const doc = await once(cdState, c + '/' + st, 'assets/maps/cd' + c + '/' + st + '.json');
      if (Z.c !== c) return;
      Z.detail.add(st);
      document.querySelectorAll('#dist g[data-g="' + st + '"] .cd').forEach(p => { const d = doc.d[p.dataset.k]; if (d) p.setAttribute('d', d); });
      outlines();
    } catch (e) { /* the whole-country lines still work */ }
  }
  function frame(b, pad) {
    let w = b[2] + 2 * pad, h = b[3] + 2 * pad;
    const ar = VB0[2] / VB0[3]; if (w / h > ar) h = w / ar; else w = h * ar;
    return [b[0] + b[2] / 2 - w / 2, b[1] + b[3] / 2 - h / 2, w, h];
  }
  function animateTo(to) {
    const from = Z.vb.slice(), svg = $('#map'), dur = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 450;
    const t0 = performance.now(), run = ++Z.anim;
    function step(t) {
      if (run !== Z.anim) return;
      const p = dur ? Math.min(1, (t - t0) / dur) : 1, e = p < .5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
      Z.vb = from.map((v, i) => v + (to[i] - v) * e);
      svg.setAttribute('viewBox', Z.vb.map(n => n.toFixed(2)).join(' '));
      if (p < 1) requestAnimationFrame(step); else distLabels();
    }
    if (dur) requestAnimationFrame(step); else step(t0);
  }
  // Zoom to the whole country (st null), a state, or, for a small city district, the district and its neighbors.
  function zoomTo(st, k) {
    Z.zoom = st && Z.map && Z.map.box[st] ? st : null; Z.close = false;
    let to = VB0.slice();
    if (Z.zoom) {
      const b = Z.map.box[Z.zoom]; to = frame(b, Math.max(b[2], b[3]) * 0.08 + 2);
      const p = k && dParts(k)[0] === Z.zoom && document.querySelector('#dist .cd[data-k="' + k + '"]');
      if (p) {
        const r = p.getBBox();
        if (r.width < to[2] * 0.18 && r.height < to[3] * 0.18) { to = frame([r.x, r.y, r.width, r.height], Math.max(r.width, r.height) * 0.8 + 1); Z.close = true; }
      }
      loadDetail(Z.zoom);
    }
    $('#zoom-all').hidden = !Z.zoom; $('#zoom-st').hidden = !Z.close;
    $('#zoom-st').textContent = Z.zoom ? '‹ All of ' + NAMES[Z.zoom] : '';
    animateTo(to); paintDistricts(); renderMapTable();
  }
  function outlines() {
    if (!dview()) return;
    const mine = S.mine && S.mine.d[Z.c];
    $('#sel-outline').setAttribute('d', S.dist ? pathOf(S.dist) : (S.state && paths[S.state]) || '');
    $('#mine-outline').setAttribute('d', mine && mine !== S.dist ? pathOf(mine) : '');
  }
  function distLabels() {
    const g = $('#dlab'); if (!g) return;
    if (!Z.zoom || !dview()) { g.innerHTML = ''; return; }
    const px = $('#map').getBoundingClientRect().width || VB0[2], fs = 12 * Z.vb[2] / px, [x0, y0, w0, h0] = Z.vb;
    g.innerHTML = Object.keys(Z.map.lab).filter(k => dParts(k)[0] === Z.zoom && dParts(k)[1] > 0).map(k => {
      const c = Z.map.lab[k];
      if (c[0] < x0 || c[0] > x0 + w0 || c[1] < y0 || c[1] > y0 + h0) return '';
      return '<text class="dlab" x="' + c[0] + '" y="' + c[1] + '" style="font-size:' + fs.toFixed(3) + 'px" fill="' + seatStyle(seatCode(k)).ink + '">' + dParts(k)[1] + '</text>';
    }).join('');
  }
  function paintDistricts() {
    if (!dview()) return;
    document.querySelectorAll('#dist .cd').forEach(p => p.setAttribute('fill', seatStyle(seatCode(p.dataset.k)).fill));
    const dc = document.querySelector('.st[data-st="DC"]'), del = CUR.seats['DC-0'];
    if (dc) dc.setAttribute('fill', del ? seatStyle(del[1]).fill : BIN.nv.fill);
    document.querySelectorAll('#dist g').forEach(g => g.classList.toggle('dim', !!Z.zoom && g.dataset.g !== Z.zoom));
    outlines(); distLabels();
  }
  function distTip(k) {
    const h = holder(k);
    return '<b>' + esc(dName(k, true)) + '</b>' + (h ? title(h.m) + ' ' + esc(h.m.name) + (h.m.party ? ' (' + esc(h.m.party) + ')' : '') +
      ': <b style="display:inline">' + esc(seatWord(h.code)) + '</b>' : '<span class="muted">Seat vacant on the day of this vote</span>');
  }
  function renderViewRow() {
    const row = $('#view-row'), m = BYID[S.vote];
    row.hidden = !m;
    if (!m) return;
    const house = m.ch === 'h';
    row.querySelector('.seg').hidden = !house; $('#view-lbl').hidden = !house;
    document.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', b.dataset.view === S.view));
    const loaded = CUR && CUR.id === m.id;
    $('#view-note').textContent = !house ? 'Senate votes are shown by state: each senator represents the whole state.'
      : S.view === 'd' && loaded && !dview() ? (!CUR.seats ? 'District results are not available for this vote.'
        : Z.missing === CUR.c ? 'The district map for the ' + ordinal(CUR.c) + ' Congress is not available yet.' : 'Loading the district map…') : '';
  }
  async function setView(v) {
    S.view = v; storeSet('rp-view', v);
    if (v === 'd' && CUR && CUR.ch === 'h' && CUR.seats) { renderViewRow(); await loadDistrictMap(CUR.c); }
    paintMap();
    if (dview() && S.state) zoomTo(S.state, S.dist);
  }

  // ---------------------------------------------------------------- address lookup
  // The Census geocoder sends no CORS headers, so it is called the way it supports for web pages (JSONP).
  // Each Congress's lines are pinned to a Census vintage; "Current" moves on when new lines are published.
  function census(addr, vintage) {
    return new Promise((resolve, reject) => {
      const cb = 'rpGeo' + Math.random().toString(36).slice(2), s = document.createElement('script');
      const t = setTimeout(() => { done(); reject(new Error('timeout')); }, 12000);
      function done() { clearTimeout(t); delete window[cb]; s.remove(); }
      window[cb] = d => { done(); resolve(d); };
      s.onerror = () => { done(); reject(new Error('network')); };
      s.src = 'https://geocoding.geo.census.gov/geocoder/geographies/onelineaddress?benchmark=Public_AR_Current&vintage=' + vintage +
        '&layers=54&format=jsonp&callback=' + cb + '&address=' + encodeURIComponent(addr);
      document.head.appendChild(s);
    });
  }
  function geoKey(geoid) {
    const st = geoid.slice(0, 2) === '72' ? 'PR' : FIPS[geoid.slice(0, 2)], d = geoid.slice(2);
    if (!st || !/^\d\d$/.test(d)) return null;
    if (NONVOTING.has(st)) return st + '-0';
    return validDist(st + '-' + +d) ? st + '-' + +d : null;
  }
  async function lookupAddress(addr) {
    const cs = Object.keys(LINES), out = {d: {}, where: ''};
    const res = await Promise.all(cs.map(c => census(addr, LINES[c].geocoder).catch(() => null)));
    if (res.every(r => r === null)) throw new Error('no answer');
    res.forEach((r, i) => {
      const m = r && ((r.result || {}).addressMatches || [])[0]; if (!m) return;
      const g = m.geographies || {}, layer = Object.keys(g).find(x => x.startsWith(cs[i] + 'th Congressional Districts'));
      const k = layer && g[layer][0] && geoKey(String(g[layer][0].GEOID));
      if (k) { out.d[cs[i]] = k; out.where = out.where || m.matchedAddress; }
    });
    return out;
  }
  async function lookupPoint(lon, lat) {
    const cs = Object.keys(LINES), out = {d: {}, where: ''};
    const q = '/MapServer/54/query?geometry=' + lon + ',' + lat + '&geometryType=esriGeometryPoint&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=GEOID,CDSESSN&returnGeometry=false&f=json';
    const res = await Promise.all(cs.map(c => getJSON('https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/' + LINES[c].tiger + q).catch(() => null)));
    if (res.every(r => r === null)) throw new Error('no answer');
    res.forEach((r, i) => {
      const a = r && (r.features || [])[0] && r.features[0].attributes;
      const k = a && String(a.CDSESSN || cs[i]) === cs[i] && geoKey(String(a.GEOID));
      if (k) out.d[cs[i]] = k;
    });
    return out;
  }
  function showFound(r) {
    const status = $('#lk-status'), cur = congressOn(new Date());
    const c = r.d[cur] ? cur : Object.keys(r.d).map(Number).sort((a, b) => a - b).pop();
    const k = c && r.d[c];
    if (!k) { status.textContent = 'No match for that address. Try adding the city, state and ZIP code, or pick a district on the map.'; return; }
    const st = dParts(k)[0], pre = r.where ? 'Matched: ' + r.where + '. ' : '';
    if (NONVOTING.has(st)) {
      status.textContent = pre + NAMES[st] + ' is represented in the House by a ' + (st === 'PR' ? 'resident commissioner' : 'delegate') + '.';
      selectState(st, true); return;
    }
    S.mine = {d: r.d, where: r.where}; storeSet('rp-mine', JSON.stringify(r.d));
    status.textContent = pre + 'Your district: ' + dName(k, true) + '.';
    if (S.view !== 'd') { S.view = 'd'; storeSet('rp-view', 'd'); }
    const key = (CUR && r.d[CUR.c]) || k;     // the map shows the lines of the vote's Congress
    (CUR && CUR.ch === 'h' && CUR.seats ? loadDistrictMap(CUR.c) : Promise.resolve()).then(() => { paintMap(); selectDistrict(key, 'lookup', CUR ? CUR.c : c); });
  }
  function mineBox(k) {
    const cur = congressOn(new Date()), next = cur + 1, dd = S.mine.d, you = S.mine.where ? 'this address' : 'your address';
    let h = '<div class="mine-box"><b>' + (S.mine.where ? 'Your address' : 'Your district') + '</b>' +
      (S.mine.where ? esc(S.mine.where) : 'Remembered on this device from an earlier visit. <button type="button" class="linkish" data-forget>Forget it</button>');
    if (dd[cur] && dd[next]) {
      const when = 'Jan. 3, ' + congressStart(next);
      h += '<p>' + (dd[next] !== dd[cur]
        ? 'New district lines take effect when the ' + ordinal(next) + ' Congress begins on ' + when + '. Under them, ' + you + ' is in <strong>' + esc(dName(dd[next])) + '</strong>.'
        : 'Under the new district lines that take effect ' + when + ', ' + you + ' stays in ' + esc(dName(dd[next])) + '.') + '</p>';
    }
    return h + '</div>';
  }
  function formerCard(m, code) {
    return '<article class="member"><div class="initials" aria-hidden="true">' + initials(m.name) + '</div><div><div class="m-name">Rep. ' + esc(m.name) +
      '</div><div class="m-meta">' + (PARTY[m.party] || esc(m.party)) + ' · ' + esc(m.now || 'No longer in office') + '</div></div><div>' + badge(code) + '</div></article>';
  }
  function renderDistrict() {
    const panel = $('#state-panel'), k = S.dist, [st, d] = dParts(k), hist = stateData.get(st) || null;
    const m = BYID[S.vote], house = !!(m && CUR && CUR.id === m.id && m.ch === 'h' && CUR.seats);
    const mine = !!(S.mine && S.mine.d[CUR ? CUR.c : (S.distC || congressOn(new Date()))] === k);
    let h = '<div class="kicker">' + (mine ? 'Your district' : 'House district') + '</div><h2>' + NAMES[st] + '</h2>' +
      '<p class="state-sub">' + dName(k) + ' · 2 senators · ' + SEATS[st] + ' House seat' + (SEATS[st] > 1 ? 's' : '') + '</p>';
    if (mine) h += mineBox(k);
    if (OPEN_STATES[st]) h += '<a class="st-link" href="' + esc(OPEN_STATES[st]) + '">Home State: ' + NAMES[st] + '’s state legislature ›</a>';
    const sh = house ? holder(k) : null;
    const now = membersOf(st, 'h').find(x => x.d === d);
    if (house) h += '<p class="del-summary">On House roll call ' + m.roll + (m.legis ? ' (' + esc(m.legis) + ')' : '') + ', ' +
      (!sh ? 'this seat was <b>vacant</b>.' : sh.code === 'X' ? 'this district’s representative <b>did not vote</b>.'
        : 'this district’s representative voted <b>' + esc(SEAT_WORD[sh.code] || 'for ' + sh.code) + '</b>.') + '</p>';
    h += '<div class="chamber-head"><h3>Representative</h3><span>' + dName(k) + '</span></div>';
    if (m && m.ch !== 'h') h += '<p class="note">The vote on the map is a Senate vote. Open “Recent votes” to see House votes.</p>';
    if (house) {
      h += sh ? (sh.m.former ? formerCard(sh.m, sh.code) : memberCard(sh.m, hist, {code: sh.code, seat: k})) : '<div class="vacant"><b>' + dName(k) + ':</b> vacant on ' + apDate(m.date) + '</div>';
      if (now && (!sh || sh.m.id !== now.id) && CUR.c === congressOn(new Date())) h += '<p class="note" style="margin-top:8px">Now held by:</p>' + memberCard(now, hist);
    } else {
      h += now ? memberCard(now, hist) : '<div class="vacant"><b>' + dName(k) + ':</b> vacant</div>';
    }
    const sen = membersOf(st, 's').sort((a, b) => (a.rank === 'senior' ? -1 : b.rank === 'senior' ? 1 : 0));
    h += '<div class="chamber-head"><h3>Senators</h3><span>' + sen.length + ' senators</span></div>';
    if (m && m.ch === 'h') h += '<p class="note">The vote on the map is a House vote. Open “Recent votes” to see Senate votes.</p>';
    h += sen.map(x => memberCard(x, hist)).join('');
    if (SEATS[st] > 1) {
      h += '<div class="chamber-head"><h3>All of ' + NAMES[st] + '’s House seats</h3><span>' + SEATS[st] + '</span></div><ul class="dlist">' + distKeys(st).map(x => {
        const hh = house ? holder(x) : null, who = house ? (hh && hh.m) : membersOf(st, 'h').find(y => y.d === dParts(x)[1]);
        return '<li class="' + (x === k ? 'on' : '') + '"><button type="button" data-dist="' + x + '"><span class="dn">' + dName(x) + '</span><span class="nm">' +
          (who ? title(who) + ' ' + esc(who.name) + (who.party ? ' (' + esc(who.party) + ')' : '') : 'Vacant') + '</span></button>' + (house ? badge(hh ? hh.code : 'V', true) : '') + '</li>';
      }).join('') + '</ul>';
    }
    panel.innerHTML = h;
  }
  // c: the Congress whose district numbering k uses (null = take the next vote's)
  async function selectDistrict(k, how, c) {
    if (!validDist(k)) return;
    const [st] = dParts(k);
    const already = Z.zoom === st;
    S.dist = k; S.distC = c === undefined ? (CUR ? CUR.c : congressOn(new Date())) : c;
    S.state = st; S.open.clear(); storeSet('rp-state', st);
    $('#state-select').value = st;
    if (!dview()) { const so = $('#sel-outline'); if (so) so.setAttribute('d', paths[st] || ''); }   // state map: outline the state
    if (dview()) {
      const p = document.querySelector('#dist .cd[data-k="' + k + '"]'), r = p && p.getBBox();
      const inView = Z.close && already && r && r.x >= Z.vb[0] && r.y >= Z.vb[1] && r.x + r.width <= Z.vb[0] + Z.vb[2] && r.y + r.height <= Z.vb[1] + Z.vb[3];
      if (inView) paintDistricts(); else zoomTo(st, k);
    }
    renderChips(); renderState(); syncHash();
    if (window.innerWidth < 960 && (how === 'lookup' || how === 'list' || (how === 'map' && already))) $('#state-panel').scrollIntoView({behavior: smooth(), block: 'start'});
    else if (how === 'lookup') $('#map-card').scrollIntoView({behavior: smooth(), block: 'start'});
    try { stateData.set(st, await loadState(st)); if (S.state === st) renderState(); } catch (e) { /* history is optional */ }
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
  function memberCard(m, hist, at) {   // at: {code, seat} when shown as the holder of a seat on the vote on the map
    const code = at ? at.code : CUR && CUR.ch === m.ch ? (CUR.pos[m.id] || (NONVOTING.has(m.st) ? null : 'O')) : null;
    const open = S.open.has(m.id);
    const img = m.photo ? '<img class="ph" loading="lazy" src="data/photos/' + m.id + '.jpg" alt="" width="52" height="64">' : '<div class="initials" aria-hidden="true">' + initials(m.name) + '</div>';
    let h = '<article class="member">' + img +
      '<div><div class="m-name">' + title(m) + ' ' + esc(m.name) + '</div>' +
      '<div class="m-meta">' + (PARTY[m.party] || esc(m.party)) + ' · ' + (at ? dName(at.seat) : seatLabel(m)) + termEnd(m) + '</div></div>' +
      '<div>' + (code ? badge(code) : '') + '</div>';
    if (NONVOTING.has(m.st)) {
      return h + '<p class="note" style="grid-column:2 / 4;margin:0">' + DELEGATE_RULE + '</p></article>';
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
    if (st && S.dist && dParts(S.dist)[0] === st) { renderDistrict(); return; }
    if (!st) {
      panel.innerHTML = '<div class="kicker">Your district</div><h2>Pick a district</h2><p class="prompt">Enter your address above, click a district or state on the map, or choose a state from the list to see your representative and senators and how each one voted.</p>';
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
      if (OPEN_STATES[st]) h += '<a class="st-link" href="' + esc(OPEN_STATES[st]) + '">Home State: ' + NAMES[st] + '’s state legislature ›</a>';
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
    S.state = st; S.dist = null; S.open.clear(); storeSet('rp-state', st);
    $('#state-select').value = st;
    const so = $('#sel-outline'); if (so) so.setAttribute('d', paths[st] || '');
    if (dview()) zoomTo(st);
    renderChips(); renderState(); syncHash();
    if (scroll && window.innerWidth < 960) $('#state-panel').scrollIntoView({behavior: 'smooth', block: 'start'});
    try { stateData.set(st, await loadState(st)); if (S.state === st) renderState(); } catch (e) { /* history is optional */ }
  }
  async function selectVote(id) {
    if (!BYID[id]) return;
    S.vote = id;
    renderMapShows(); renderVotes(); renderHighlights(); syncHash();
    const was = dview();
    try {
      const v = await loadVote(id);
      if (S.vote !== id) return;
      CUR = v;
      if (CUR.ch === 'h' && CUR.seats && S.view === 'd') {
        renderViewRow();
        await loadDistrictMap(CUR.c);
        if (S.vote !== id) return;
        renderViewRow();
      }
    } catch (e) {
      if (S.vote === id) $('#map-shows').insertAdjacentHTML('beforeend', '<p class="notice">This vote’s details could not be loaded. Please try again.</p>');
      return;
    }
    // "Your district" follows the lines of the vote's Congress (district numbers changed in some states).
    if (S.dist && S.distC !== CUR.c) {
      if (S.distC && S.mine && S.mine.d[S.distC] === S.dist && S.mine.d[CUR.c]) { S.dist = S.mine.d[CUR.c]; syncHash(); }
      S.distC = CUR.c;
    }
    paintMap(); renderMapShows(); renderState();
    if (!was && dview() && S.dist) zoomTo(dParts(S.dist)[0], S.dist);
  }
  function smooth() { return matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'; }
  function showMap() {
    const r = $('#map-box').getBoundingClientRect();
    if (r.top >= 0 && r.bottom <= window.innerHeight) return;   // already fully on screen
    $('#map-card').scrollIntoView({behavior: smooth(), block: 'start'});
  }
  function syncHash() { history.replaceState(null, '', '#' + (S.dist || S.state || '') + '/' + (S.vote || '')); }
  function readHash() {
    const [a, id] = decodeURIComponent(location.hash.slice(1)).split('/');
    const m = (a || '').match(/^([A-Z]{2})(?:-(\d{1,2}))?$/), st = m && NAMES[m[1]] ? m[1] : null;
    const dist = st && m[2] != null ? st + '-' + Number(m[2]) : null;
    return {st, dist: validDist(dist) ? dist : null, id: id || null};
  }

  // ---------------------------------------------------------------- events
  document.addEventListener('click', e => {
    const t = e.target;
    const vb = t.closest('[data-vote]');
    // Picking a vote anywhere but the state panel brings the map into view, so readers see it change.
    if (vb) { selectVote(vb.dataset.vote); if (!vb.closest('#state-panel')) showMap(); return; }
    const dk = t.closest('[data-dist]');
    if (dk) { selectDistrict(dk.dataset.dist, 'list'); return; }
    const vw = t.closest('[data-view]');
    if (vw) { setView(vw.dataset.view); return; }
    if (t.closest('#zoom-all')) { zoomTo(null); return; }
    if (t.closest('#zoom-st')) { zoomTo(Z.zoom); return; }
    if (t.closest('[data-forget]')) { S.mine = null; storeSet('rp-mine', null); renderState(); paintMap(); return; }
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
  $('#lookup').addEventListener('submit', async e => {
    e.preventDefault();
    const addr = $('#addr').value.trim(); if (!addr) return;
    $('#lk-status').textContent = 'Looking up your district…';
    try { showFound(await lookupAddress(addr)); }
    catch (err) { $('#lk-status').textContent = 'The Census address service did not answer. Please try again in a minute, or pick a district on the map.'; }
  });
  $('#geo-btn').addEventListener('click', () => {
    const status = $('#lk-status');
    if (!navigator.geolocation) { status.textContent = 'This browser cannot share a location. Try entering an address.'; return; }
    status.textContent = 'Finding your district…';
    navigator.geolocation.getCurrentPosition(async pos => {
      try { showFound(await lookupPoint(pos.coords.longitude.toFixed(5), pos.coords.latitude.toFixed(5))); }
      catch (err) { status.textContent = 'The Census district map did not answer. Please try entering an address.'; }
    }, () => { status.textContent = 'Location was not shared. Try entering an address instead.'; }, {timeout: 10000, maximumAge: 300000});
  });
  $('#pick-btn').addEventListener('click', () => $('#map-card').scrollIntoView({behavior: smooth(), block: 'start'}));
  let resizeTimer;
  window.addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(distLabels, 150); });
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
    MEMBERS.forEach(m => { MEMBY[m.id] = m; });
    const updated = [];
    if (META.latest_vote) updated.push('Latest vote ' + apDate(META.latest_vote));
    if (META.last_checked) {
      // show the check date in Eastern time, where Congress meets
      const et = new Date(META.last_checked).toLocaleDateString('en-CA', {timeZone: 'America/New_York'});
      updated.push('Checked ' + apDate(et));
    }
    $('#updated').textContent = 'Official records from Congress.gov and Senate.gov · Updated daily' + (updated.length ? ' · ' + updated.join(' · ') : '');

    const hash = readHash();
    S.view = storeGet('rp-view') === 's' ? 's' : 'd';
    try {   // "your district", remembered on this device by an earlier address lookup (district numbers only)
      const d = JSON.parse(storeGet('rp-mine') || 'null');
      if (d && typeof d === 'object' && Object.keys(d).length && Object.values(d).every(validDist)) S.mine = {d, where: ''};
    } catch (e) { /* ignore */ }
    S.state = hash.st || (NAMES[storeGet('rp-state')] ? storeGet('rp-state') : null);
    S.dist = hash.dist || (!hash.st && S.mine ? S.mine.d[congressOn(new Date())] || null : null);
    S.distC = hash.dist ? null : congressOn(new Date());
    if (S.dist) S.state = dParts(S.dist)[0];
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
    if (S.dist) selectDistrict(S.dist, 'init', S.distC);
    else if (S.state) selectState(S.state, false);
  }
  init();
})();

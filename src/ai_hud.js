// The host calls init after navigation. No input listeners, focus targets or game DOM writes.
(() => {
  if (window !== window.top || window.__gbHud) return;

  const host = document.createElement('div');
  host.id = '__gb_ai_hud_host';
  host.setAttribute('aria-hidden', 'true');
  host.style.cssText = 'all:initial!important;position:fixed!important;inset:0!important;pointer-events:none!important;z-index:2147483647!important;user-select:none!important';
  const shadow = host.attachShadow({ mode: 'open' });
  shadow.innerHTML = `
    <style>
      * { box-sizing:border-box; pointer-events:none!important }
      #layer { --cyan:#5ee7fa; --muted:#a0b1c7; --line:#a6c8ff26; --green:#58efaf; --red:#ff6379;
        color:#edf5ff; font:12px/1.4 ui-monospace,"SF Mono",Menlo,monospace;
        font-variant-numeric:tabular-nums; text-align:left; direction:ltr }
      aside { position:fixed; right:12px; top:50%; transform:translateY(-50%); width:268px; max-height:calc(100vh - 96px);
        background:rgba(9,14,24,0.84); backdrop-filter:blur(10px); border:1px solid #b0ceff38;
        border-radius:13px; overflow:hidden; box-shadow:0 6px 14px #0004 }
      section { padding:11px 13px; border-top:1px solid var(--line) }
      section:first-child { border:0; background:linear-gradient(115deg,#23648733,transparent) }
      .row { display:flex; align-items:center; gap:7px; min-width:0 }
      .row + .row { margin-top:6px }
      .clip { min-width:0; overflow:hidden; white-space:nowrap; text-overflow:ellipsis }
      .end { margin-left:auto }
      .dim, small { color:var(--muted); font-size:11px }
      strong { font:700 11px/1.4 system-ui,sans-serif; letter-spacing:1.3px; color:var(--cyan) }
      .rec { color:var(--red); font-weight:800 }
      .rec:before { content:""; display:inline-block; width:7px; height:7px; margin-right:5px;
        background:currentColor; border-radius:50%; animation:pulse 1.6s infinite }
      @keyframes pulse { 50% { box-shadow:0 0 0 4px #ff637928 } }
      #clock { font-size:15px; font-weight:600 }
      #slug { font-size:14px; font-weight:bold; margin:7px 0 5px }
      #track { display:inline-block; padding:2px 6px; border:1px solid #5ee7fa40;
        border-radius:5px; background:#5ee7fa0d; color:var(--cyan); font-size:11px }
      #model { margin-left:auto; text-align:right }
      #action { color:var(--cyan); font-weight:700; font-size:14px; overflow-wrap:anywhere; margin-top:7px }
      #goal, #action { display:-webkit-box; -webkit-box-orient:vertical; -webkit-line-clamp:2; overflow:hidden }
      #goal { color:#c6d4e7; margin-top:4px; overflow-wrap:anywhere }
      #input { margin-top:5px; color:#ffc76f }
      #fps { font-size:25px; font-weight:bold; letter-spacing:-1px }
      #chart { width:140px; height:32px; border-bottom:1px solid var(--line);
        background:repeating-linear-gradient(90deg,var(--line) 0 1px,transparent 1px 18px) }
      .pair { flex:1; min-width:0 }
      .pair + .pair { border-left:1px solid var(--line); padding-left:12px }
      .pair b { font-size:15px }
      #meter { width:144px; height:8px; border-radius:2px; background:#354158;
        mask:repeating-linear-gradient(90deg,black 0 4px,transparent 4px 6px) }
      #vu { height:100%; background:linear-gradient(90deg,#40e9b2 55%,#ffcf60 80%,#ff6379);
        transform-origin:left; transform:scaleX(0); transition:transform 120ms linear }
      #feed { min-height:103px; margin-top:6px }
      #feed .row { margin:0; height:21px; font-size:11px; gap:5px }
      #feed .row:first-child { color:var(--cyan) }
      #feed small { min-width:49px }
      .fx { position:fixed; overflow:visible; color:var(--cyan); filter:drop-shadow(0 0 3px #06b9eb);
        animation:fade 900ms ease-in forwards }
      .target { width:30px; height:30px; margin:-15px; background:
        linear-gradient(currentColor,currentColor) center/2px 100% no-repeat,
        linear-gradient(currentColor,currentColor) center/100% 2px no-repeat; animation-duration:750ms }
      .target:after { content:""; position:absolute; inset:4px; border:1px solid currentColor;
        border-radius:50%; animation:wave 750ms ease-out forwards }
      @keyframes wave { to { transform:scale(3.3); opacity:0 } }
      @keyframes fade { 0%,35% { opacity:1 } to { opacity:0 } }
      #caps { position:fixed; bottom:17px; right:14px; display:flex; justify-content:flex-end;
        gap:6px; max-width:260px; overflow:hidden }
      kbd { color:var(--cyan); background:#081621eb; padding:6px 10px; border:1px solid #64e7fb;
        border-bottom-width:3px; border-radius:7px; font:bold 14px ui-monospace,monospace }
    </style>
    <div id="layer">
      <aside>
        <section>
          <div class="row"><span class="rec">REC</span><strong>AI PLAYING</strong><span id="clock" class="end"></span></div>
          <div id="slug" class="clip"></div>
          <div id="track"></div>
          <div id="model" class="dim clip"></div>
        </section>
        <section>
          <div class="row"><strong>AI DECISION</strong><span id="steps" class="end dim"></span></div>
          <div id="action">—</div><div id="goal"></div><div id="input" class="clip"></div>
        </section>
        <section>
          <div class="row"><b id="fps">—</b><small>FPS</small>
            <svg id="chart" class="end" viewBox="0 0 140 32"><path id="line" fill="none" stroke-width="2" stroke-linejoin="round"/></svg>
          </div>
          <div class="row">
            <div class="pair"><small>Frame P95</small><br><b id="frame"></b> <small>ms</small></div>
            <div class="pair"><small>Input P95</small><br><b id="latency"></b> <small>ms</small></div>
          </div>
          <div class="row"><small>Audio</small><b id="audio"></b><div id="meter" class="end"><div id="vu"></div></div></div>
          <div class="row dim">Errors<span class="end">Console <b id="console"></b></span>Page <b id="page"></b> HTTP <b id="http"></b></div>
          <div class="row"><small>GPU</small><span class="clip dim" id="gpu"></span></div>
        </section>
        <section><div class="row"><strong>LIVE ACTION FEED</strong><small class="end">Δ frame</small></div><div id="feed"></div></section>
      </aside>
      <div id="effects"></div><div id="caps"></div>
    </div>`;
  const $ = id => shadow.getElementById(id);
  const write = (id, value) => { $(id).textContent = value ?? '—'; };
  const samples = [];
  let origin = performance.now(), timer;
  const elapsed = () => (performance.now() - origin) / 1000;
  const pad = n => String(Math.floor(n)).padStart(2, '0');
  function p95(values) {
    if (!values?.length) return '—';
    return [...values].sort((a,b) => a-b)[Math.ceil(values.length * .95)-1].toFixed(1);
  }
  function refresh() {
    const t = elapsed();
    write('clock', pad(t / 60) + ':' + pad(t % 60));
    const st = window.__gbv3;
    if (!st) return;
    const fps = st.liveFps;
    if (Number.isFinite(fps)) {
      const color = fps >= 55 ? 'var(--green)' : fps >= 30 ? '#ffca62' : 'var(--red)';
      write('fps', fps.toFixed(1));
      $('fps').style.color = color;
      samples.push(fps);
      if (samples.length > 40) samples.shift();
      const max = Math.max(65, ...samples);
      $('line').setAttribute('stroke', color);
      $('line').setAttribute('d', samples.map((v,i) =>
        (i ? 'L' : 'M') + ((40-samples.length+i)*139/39).toFixed(1) + ' ' + (30-v*28/max).toFixed(1)).join(' '));
    }
    write('frame', p95(st.rafDeltas));
    write('latency', p95(st.inputLatencies));
    write('audio', st.audioStarts);
    $('vu').style.transform = 'scaleX(' + Math.min(1, st.audioLivePeak ?? 0) + ')';
  }
  function setErrors(errors) {
    for (const id of ['console','page','http']) {
      write(id, errors[id]);
      $(id).style.color = errors[id] > 0 ? 'var(--red)' : 'var(--green)';
    }
  }
  function init({slug,track,model,gpu,elapsedMs=0,step=0}) {
    origin = performance.now() - elapsedMs;
    write('slug', slug);
    write('track', track === 'whitebox_rsi' || track === 'B' ? 'Track B · RSIGames-Play' : 'Track A · 黑盒');
    write('model', model);
    write('gpu', gpu?.match(/ANGLE Metal Renderer:\s*([^,]+)/)?.[1]?.replace(/$/, ' Metal') || gpu);
    write('steps', 'Steps: #' + step);
    if (!host.isConnected) document.documentElement.append(host);
    clearInterval(timer);
    refresh();
    timer = setInterval(refresh, 250);
  }

  const held = new Set(), taps = new Map();
  function renderKeys() {
    $('caps').replaceChildren(...[...new Set([...held,...taps.keys()])].map(key => {
      const el = document.createElement('kbd');
      el.textContent = key === ' ' ? 'SPACE' : key.replace(/^Key(?=[A-Z]$)/,'').toUpperCase();
      return el;
    }));
  }
  function effects({action,x,y,x2,y2,keys=[],durationMs}) {
    if (action === 'hold_keys') {
      held.clear();
      keys.forEach(k => held.add(k));
      renderKeys();
    } else if (keys.length) {
      for (const k of keys) {
        clearTimeout(taps.get(k));
        taps.set(k, setTimeout(() => { taps.delete(k); renderKeys(); }, Math.max(650,durationMs || 0)));
      }
      renderKeys();
    }
    if (![x,y].every(Number.isFinite)) return;
    let el;
    if (['click','dblclick','burst_click'].includes(action)) {
      el = document.createElement('div');
      el.className = 'fx target';
      el.style.left = x + 'px';
      el.style.top = y + 'px';
    } else if (action === 'drag' && [x2,y2].every(Number.isFinite)) {
      el = document.createElementNS('http://www.w3.org/2000/svg','svg');
      el.setAttribute('class','fx');
      el.style.cssText = 'inset:0;width:100%;height:100%';
      el.innerHTML = `<line x1="${x}" y1="${y}" x2="${x2}" y2="${y2}" stroke="currentColor" stroke-width="2"/>
        <circle cx="${x}" cy="${y}" r="5" fill="currentColor"/><circle cx="${x2}" cy="${y2}" r="5" fill="currentColor"/>`;
    } else return;
    $('effects').append(el);
    setTimeout(() => el.remove(), action === 'drag' ? 900 : 750);
  }
  function mark(row, changed) {
    if (!row) return;
    row.lastChild.textContent = changed == null ? '·' : changed ? '●' : '○';
    row.lastChild.style.color = changed ? 'var(--green)' : 'var(--muted)';
  }
  function pushAction(event) {
    const {step,action,subgoal,x,y,x2,y2,keys,detail,frameChanged,inputOnly,updateOnly} = event;
    const feed = $('feed');
    if (updateOnly) {
      mark([...feed.children].find(el => el.dataset.step === String(step)), frameChanged);
      return;
    }
    effects(event);
    const point = Number.isFinite(x) && Number.isFinite(y) ? '(' + Math.round(x) + ', ' + Math.round(y) + ')' : '';
    const params = detail || keys?.join('+') || (action === 'drag' ? point + ' → (' + x2 + ', ' + y2 + ')' : point);
    const label = [action,params].filter(Boolean).join(' ');
    if (inputOnly) {
      write('input', action === 'hold_keys' && !keys.length ? '' : label);
      if (action === 'move' || (action === 'hold_keys' && !keys.length)) return;
    } else {
      write('steps', 'Steps: #' + step);
      write('action', label);
      write('goal', subgoal || '');
      write('input', '');
    }
    const row = document.createElement('div');
    row.className = 'row';
    if (!inputOnly) row.dataset.step = step;
    row.innerHTML = '<small></small><span class="clip"></span><b class="end"></b>';
    row.firstChild.textContent = '+' + elapsed().toFixed(1) + 's';
    row.children[1].textContent = label;
    mark(row, frameChanged);
    feed.prepend(row);
    if (feed.children.length > 5) feed.lastChild.remove();
  }
  window.__gbHud = {
    init, pushAction, setErrors,
    setVisible(visible) { $('layer').style.display = visible ? '' : 'none'; }
  };
})();

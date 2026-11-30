// Library page, Strat caller tab: drop FACEIT demos to (re)learn the squad, see what the bot learned, start / stop it.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const pct = (x) => x == null ? '–' : `${Math.round(x * 100)}%`;
  const mapName = (k) => k.replace(/^de_/, '').replace(/_(T|CT)$/, ' $1');
  let data = null, open = false, timer = null, uploading = 0;

  async function load() {
    try {
      const r = await fetch('/api/bot');
      if (!r.ok) throw new Error(r.statusText);
      data = await r.json(); render();
    } catch (e) {   // unknown state: no start / stop until the server answers
      $('bot-state').textContent = 'unknown'; $('bot-state').className = 'badge'; $('bot-toggle').disabled = true;
      $('bot-job').innerHTML = `<span class="err">Could not reach the app: ${esc(e.message)}</span> <button class="small" id="bot-retry">Retry</button>`;
      $('bot-retry').onclick = load;
    }
    clearTimeout(timer);
    if (open && (data?.running || data?.job.state === 'running' || uploading)) timer = setTimeout(load, 3000);
  }

  function render() {
    const d = data, p = d.profile;
    $('bot-state').textContent = d.running ? 'running' : d.elsewhere ? 'running outside the app' : 'stopped';
    $('bot-state').className = 'badge' + (d.running || d.elsewhere ? ' ok' : '');
    $('bot-toggle').textContent = d.running ? 'Stop bot' : 'Start bot';
    $('bot-toggle').disabled = d.elsewhere || (!d.running && !d.ready.token);
    const job = d.job;
    $('bot-job').textContent = job.state === 'running' ? `learning… ${job.log.at(-1) || ''}`
      : job.state === 'error' ? job.log.at(-1) || 'failed'
      : (p.demos ? `Learned from ${p.demos} demos, ${p.rounds} rounds` : 'Nothing learned yet')
        + (d.demos && d.demos !== p.demos ? ` · ${d.demos} demos waiting in the bot's folders` : '')
        + (d.ready.token ? '' : ' · to start the bot, add your Discord bot token to data/strat_caller/secrets.toml')
        + (d.ready.faceit ? '' : ' · no FACEIT key, so calls are not paired with matches');

    const keys = Object.keys(p.maps);
    const maps = [...new Set(keys.map(k => k.replace(/_(T|CT)$/, '')))];
    const sel = $('bot-map'), cur = sel.value || maps.sort((a, b) => (p.maps[b + '_T']?.rounds || 0) - (p.maps[a + '_T']?.rounds || 0))[0] || '';
    sel.innerHTML = maps.map(m => `<option value="${esc(m)}">${esc(m.replace(/^de_/, ''))}</option>`).join('');
    sel.value = cur; sel.hidden = !maps.length;

    const players = Object.values(p.players).sort((a, b) => b.rounds - a.rounds);
    $('bot-sum').textContent = players.length ? `slots from the demos · spots 20 s into the round on ${cur.replace(/^de_/, '')}` : '';
    $('bot-players').innerHTML = players.length ? `<thead><tr><th>Player</th><th>Rounds</th><th>Plays best</th><th>Avoid</th><th>Entry</th><th title="trade kills per round">Trades</th><th title="grenades per round">Util</th><th class="wrap" title="where they stand 20 s into the round, most often first">T spots</th><th class="wrap">CT spots</th></tr></thead><tbody>`
      + players.map(x => `<tr><td class="name">${esc(x.nick)}</td><td>${x.rounds}</td><td>${esc((x.preferred_slots || []).join(', ') || '–')}</td>`
        + `<td>${esc((x.avoid_slots || []).join(', ') || '–')}</td><td>${pct(x.entry_rate)}</td><td>${x.trade_per_round?.toFixed(2) ?? '–'}</td><td>${x.util_per_round?.toFixed(1) ?? '–'}</td>`
        + `<td class="wrap">${esc((x.usual_spots?.[cur + '_T'] || []).join(', ') || '–')}</td><td class="wrap">${esc((x.usual_spots?.[cur + '_CT'] || []).join(', ') || '–')}</td></tr>`).join('') + '</tbody>'
      : '<tbody><tr><td class="wrap">Drop demos above: the bot needs them to know your roles.</td></tr></tbody>';

    $('bot-maps').innerHTML = keys.length ? '<thead><tr><th>Map</th><th>Rounds</th><th>Won</th><th title="how much the time of the first kill varies: wide means you play off the clock, not a set default">First kill spread</th><th class="wrap">Where you stand 20 s in (players there per round)</th></tr></thead><tbody>'
      + keys.sort((a, b) => p.maps[b].rounds - p.maps[a].rounds).map(k => {
        const m = p.maps[k], setup = Object.entries(m.setup_20s || {}).slice(0, 4).map(([pl, n]) => `${pl} ${n}`).join(', ');
        return `<tr><td class="name">${esc(mapName(k))}</td><td>${m.rounds}</td><td>${pct(m.win_rate)}</td><td>${m.first_kill_s?.iqr ?? '–'} s</td><td class="wrap">${esc(setup || '–')}</td></tr>`;
      }).join('') + '</tbody>' : '<tbody><tr><td class="wrap">Each map you played shows up here once the bot learns from your demos.</td></tr></tbody>';

    $('bot-calls').textContent = `${d.calls} calls so far`;
    $('bot-strats').innerHTML = d.strats.length ? '<thead><tr><th>Strat</th><th>Map</th><th>Won</th></tr></thead><tbody>'
      + d.strats.map(s => `<tr${s.enabled ? '' : ' class="dead"'}><td class="name">${esc(s.name)}</td><td>${esc(mapName(s.map + '_' + s.side))}</td><td>${s.w}/${s.w + s.l}</td></tr>`).join('') + '</tbody>'
      : '<tbody><tr><td class="wrap">Win rates show up here after the first match the bot called.</td></tr></tbody>';
    $('bot-log').textContent = d.log.join('\n') || 'The bot has not run from the app yet.';
  }

  $('bot-map').onchange = render;
  $('bot-toggle').onclick = async () => {
    $('bot-toggle').disabled = true;
    const r = await fetch(`/api/bot/${data?.running ? 'stop' : 'start'}`, { method: 'POST' });
    if (!r.ok) { const j = await r.json().catch(() => ({})); $('bot-job').textContent = j.detail || r.statusText; }
    load();
  };

  // ---- drop demos: upload each, then learn once from the whole folder ----
  const drop = $('bot-drop'), input = $('bot-file');
  drop.addEventListener('click', (e) => { if (!e.target.closest('.uploads')) input.click(); });
  drop.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); } });
  input.onchange = () => { send([...input.files]); input.value = ''; };
  ['dragenter', 'dragover'].forEach(n => drop.addEventListener(n, e => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(n => drop.addEventListener(n, e => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', e => send([...e.dataTransfer.files]));

  function upload(f, onProgress) {
    return new Promise((resolve, reject) => {
      const fd = new FormData(); fd.append('file', f, f.name);
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/bot/demos');
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
      xhr.onload = () => xhr.status < 300 ? resolve() : reject(new Error((() => { try { return JSON.parse(xhr.responseText).detail; } catch (_) { return xhr.statusText; } })()));
      xhr.onerror = () => reject(new Error('network error'));
      xhr.send(fd);
    });
  }
  async function send(files) {
    const ok = files.filter(f => /\.dem(\.zst)?$/i.test(f.name));
    for (const f of files) if (!ok.includes(f)) {   // shown in the list, where the status line cannot overwrite it
      const el = document.createElement('div'); el.className = 'upload';
      el.innerHTML = `<div class="row"><span>${esc(f.name)}</span><span class="muted">not a .dem / .dem.zst file</span></div>`;
      $('bot-uploads').appendChild(el); setTimeout(() => el.remove(), 6000);
    }
    if (!ok.length) return;
    uploading++;
    for (const f of ok) {   // one at a time: demos are 150-400 MB each
      const el = document.createElement('div'); el.className = 'upload';
      el.innerHTML = `<div class="row"><span>${esc(f.name)}</span><span class="muted st">waiting…</span></div><span class="progress"><div style="width:0%"></div></span>`;
      $('bot-uploads').appendChild(el);
      const bar = el.querySelector('.progress > div'), st = el.querySelector('.st');
      try {
        await upload(f, p => { bar.style.width = Math.round(p * 100) + '%'; st.textContent = `uploading… ${Math.round(p * 100)}%`; });
        st.textContent = 'saved'; setTimeout(() => el.remove(), 2500);
      } catch (err) { st.textContent = 'failed: ' + err.message; }
    }
    uploading--;
    await fetch('/api/bot/learn', { method: 'POST' });
    load();
  }

  document.addEventListener('bot-tab', (e) => { open = e.detail; if (open) load(); else clearTimeout(timer); });
  if (!$('view-bot').hidden) { open = true; load(); }   // opened on #bot: clips.js showed the tab before this file ran
})();

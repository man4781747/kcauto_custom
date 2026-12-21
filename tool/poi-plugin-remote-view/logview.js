// Log page served at GET /log: kcauto's actions as a searchable table with a
// detail pane. It never loads /stream and never sends input, so it is cheap to
// leave open while kcauto runs.
const { commonCss, clientCommon } = require('./client-common')

const css = `
  #app { display: flex; flex-direction: column; height: 100%; }
  #top { padding: 16px 24px; border-bottom: 1px solid var(--line); display: flex; flex-direction: column; gap: 14px; }
  #now { display: flex; align-items: center; gap: 12px; min-width: 0; }
  #now-text { font-size: 18px; font-weight: 600; flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  #now-state, #now-since, #conn { font-size: 13px; white-space: nowrap; }
  #now-since, #conn { color: var(--muted); font-variant-numeric: tabular-nums; }
  #tools { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  #search { display: flex; align-items: center; gap: 8px; height: 38px; width: 280px; max-width: 100%; padding: 0 12px;
            border: 1px solid var(--line2); border-radius: 8px; background: var(--panel); color: var(--muted); }
  #search input { flex: 1; min-width: 0; border: 0; background: transparent; outline: none; }
  #tools .right { margin-left: auto; display: flex; gap: 8px; }
  #pause[aria-pressed=true] { background: #2b3542; border-color: #2b3542; }
  #body { flex: 1; min-height: 0; display: flex; }
  #table { flex: 1; min-width: 0; overflow: auto; }
  .tr { display: grid; grid-template-columns: 84px 72px 84px minmax(0, 1fr) 110px; gap: 12px; padding: 10px 24px;
        border-bottom: 1px solid #1a2028; align-items: baseline; }
  .th { position: sticky; top: 0; background: var(--bg); font-size: 12px; font-weight: 600; color: var(--muted);
        border-bottom-color: var(--line); z-index: 1; }
  .tr > :last-child { text-align: right; white-space: nowrap; }
  .tr .tgt { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .tr .tm { color: var(--muted); font-variant-numeric: tabular-nums; }
  .tr .md { color: var(--kc); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  button.tr { width: 100%; border: 0; border-bottom: 1px solid #1a2028; background: transparent; text-align: left; cursor: pointer; }
  button.tr:hover { background: #141a22; }
  button.tr.fail { background: var(--bad-bg); } button.tr.fail .tgt { color: #ffb0b0; }
  button.tr[aria-selected=true] { background: var(--sel); box-shadow: inset 3px 0 0 var(--kc); }
  .src { font-size: 11px; color: var(--muted); margin-right: 6px; }
  #detail { width: 340px; flex-shrink: 0; border-left: 1px solid var(--line); padding: 20px 22px; display: flex;
            flex-direction: column; gap: 16px; overflow-y: auto; }
  #detail .cap { font-size: 12px; font-weight: 600; color: var(--muted); }
  #d-title { font-size: 20px; font-weight: 700; margin: 0; word-break: break-all; }
  #d-fields { display: grid; grid-template-columns: 72px minmax(0, 1fr); gap: 10px 12px; margin: 0; }
  #d-fields dt { color: var(--muted); } #d-fields dd { margin: 0; word-break: break-all; }
  #map { position: relative; width: 100%; aspect-ratio: 1200 / 720; background: var(--panel); border: 1px solid #2a313b; border-radius: 8px; overflow: hidden; }
  #map .bx { position: absolute; border: 2px solid; }
  #map .pt { position: absolute; width: 12px; height: 12px; margin: -6px 0 0 -6px; border-radius: 50%; border: 2px solid #f0a050; }
  #map .cap2 { position: absolute; left: 8px; bottom: 6px; font-size: 12px; color: var(--muted); }
  @media (max-width: 900px) {
    #body { flex-direction: column; } #detail { width: auto; border-left: 0; border-top: 1px solid var(--line); }
    .tr { grid-template-columns: 70px 56px 64px minmax(0, 1fr) 90px; padding: 10px 14px; gap: 8px; }
  }
`

const body = `
<div id="app">
  <header id="top">
    <div id="now" aria-live="polite">
      <span class="dot" id="d-feed"></span>
      <span class="pill" id="now-mod">—</span>
      <span id="now-text" class="st-muted">等待 kcauto 回報…</span>
      <span id="now-state"></span>
      <span id="now-since" title="本模組已進行"></span>
    </div>
    <div id="tools">
      <label id="search">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="M20 20l-4-4"></path></svg>
        <input id="q" type="search" placeholder="搜尋素材或動作" aria-label="搜尋素材或動作">
      </label>
      <div class="chips" role="radiogroup" aria-label="篩選">
        <label><input type="radio" name="filter" value="all" checked><span>全部</span></label>
        <label><input type="radio" name="filter" value="pointer"><span>點擊</span></label>
        <label><input type="radio" name="filter" value="check"><span>尋找</span></label>
        <label><input type="radio" name="filter" value="fail"><span>只看失敗</span></label>
      </div>
      <label class="check" style="display:flex;align-items:center;gap:8px;font-size:13px;color:var(--muted)"><input type="checkbox" id="show-hover">含滑鼠移動</label>
      <div class="right">
        <span id="conn">連線中…</span>
        <button class="btn" id="pause" aria-pressed="false">暫停捲動</button>
        <a class="btn" id="to-view" href="/">回到畫面版</a>
      </div>
    </div>
  </header>
  <div id="body">
    <div id="table" role="listbox" aria-label="動作紀錄">
      <div class="tr th" role="presentation"><span>時間</span><span>模組</span><span>動作</span><span>目標</span><span>結果</span></div>
      <div id="rows"></div>
    </div>
    <aside id="detail" aria-live="polite">
      <div class="cap">選取的動作</div>
      <h2 id="d-title">點左邊任一筆紀錄看詳情</h2>
      <dl id="d-fields"></dl>
      <div id="map"><span class="cap2">位置示意（不是畫面截圖）</span></div>
    </aside>
  </div>
</div>
`

function logClient(W, H) {
    const RV = window.RV
    const $ = id => document.getElementById(id)
    const rowsBox = $('rows')
    const feed = new RV.Feed()
    $('to-view').href = '/?token=' + encodeURIComponent(RV.token)

    let paused = false, missed = 0, selected = null
    const q = $('q'), showHover = $('show-hover'), pause = $('pause')
    showHover.checked = RV.store.get('log.hover', false)
    const filterOf = () => document.querySelector('input[name=filter]:checked').value
    const visible = r => {
        if (RV.isHover(r) && !showHover.checked) return false
        const f = filterOf()
        if (f === 'pointer' && RV.kind(r) !== 'pointer') return false
        if (f === 'check' && RV.kind(r) !== 'check') return false
        if (f === 'fail' && !RV.isFail(r)) return false
        const s = q.value.trim().toLowerCase()
        if (s && !(RV.verb(r.type) + ' ' + RV.target(r) + ' ' + RV.moduleName(r.mod) + ' ' + (r.asset || '')).toLowerCase().includes(s)) return false
        return true
    }

    const rowEls = new Map()
    const fill = (b, r) => {
        b.textContent = ''
        b.className = 'tr' + (RV.isFail(r) ? ' fail' : '')
        b.setAttribute('aria-selected', String(r === selected))
        const tgt = RV.el('span', 'tgt')
        if (r.source !== 'kcauto') tgt.append(RV.el('span', 'src', RV.SOURCES[r.source] || r.source))
        tgt.append(RV.target(r))
        const s = RV.status(r)
        b.append(RV.el('span', 'tm', RV.time(r.at)), RV.el('span', 'md', RV.moduleName(r.mod)),
            RV.el('span', '', RV.verb(r.type)), tgt, RV.el('span', 'st-' + s.cls, s.text))
    }
    const make = r => {
        const b = RV.el('button')
        b.type = 'button'
        b.setAttribute('role', 'option')
        fill(b, r)
        b.addEventListener('click', () => select(r))
        rowEls.set(r.id, b)
        return b
    }
    const render = () => {
        rowsBox.textContent = ''
        rowEls.clear()
        missed = 0
        updatePause()
        const shown = feed.rows.filter(visible)
        for (let i = shown.length - 1; i >= 0; i--) rowsBox.append(make(shown[i]))
        if (!shown.length) rowsBox.append(RV.el('div', 'empty', feed.rows.length ? '沒有符合條件的動作' : '還沒有動作'))
    }
    const insert = r => {
        if (!visible(r)) return
        if (paused) { missed += 1; updatePause(); return }
        const empty = rowsBox.querySelector('.empty')
        if (empty) empty.remove()
        rowsBox.prepend(make(r))
        while (rowsBox.children.length > 300) rowsBox.lastChild.remove()
    }
    const updatePause = () => {
        pause.setAttribute('aria-pressed', String(paused))
        pause.textContent = paused ? (missed ? '繼續（' + missed + ' 筆新動作）' : '繼續捲動') : '暫停捲動'
    }
    pause.addEventListener('click', () => { paused = !paused; if (!paused) render(); else updatePause() })
    q.addEventListener('input', render)
    showHover.addEventListener('change', () => { RV.store.set('log.hover', showHover.checked); render() })
    document.querySelectorAll('input[name=filter]').forEach(r => r.addEventListener('change', render))

    // ------------------------------------------------------------- detail
    const pct = (v, total) => (v / total * 100) + '%'
    const select = r => {
        const old = selected && rowEls.get(selected.id)
        selected = r
        if (old) old.setAttribute('aria-selected', 'false')
        const b = rowEls.get(r.id)
        if (b) b.setAttribute('aria-selected', 'true')
        showDetail()
    }
    const showDetail = () => {
        const r = selected
        if (!r) return
        $('d-title').textContent = RV.verb(r.type) + ' ' + RV.target(r)
        const s = RV.status(r)
        const fields = [
            ['時間', RV.timeMs(r.at)],
            ['模組', RV.moduleName(r.mod)],
            ['來源', r.poi && r.source === 'kcauto' ? 'kcauto → poi' : RV.SOURCES[r.source] || r.source],
            ['素材', r.asset || ''],
            ['名稱', r.name || ''],
            ['說明', r.text || ''],
            ['區域', RV.box(r.region)],
            ['找到位置', RV.box(r.match)],
            ['目標點', RV.xy(r.target)],
            ['實際點擊', r.poi && r.poi.x !== undefined ? RV.xy(r.poi) + (r.poi.end ? ' → ' + RV.xy(r.poi.end) : '') : ''],
            ['結果', s.text],
            ['錯誤', r.poi && r.poi.error ? r.poi.error : ''],
            ['快取', r.cached ? '用上一張截圖' : '']
        ]
        const dl = $('d-fields')
        dl.textContent = ''
        for (const [k, v] of fields) if (v) dl.append(RV.el('dt', '', k), RV.el('dd', '', v))
        const map = $('map')
        map.querySelectorAll('.bx, .pt').forEach(n => n.remove())
        const addBox = (rg, color) => {
            if (!rg) return
            const d = RV.el('div', 'bx')
            Object.assign(d.style, { left: pct(rg.x, W), top: pct(rg.y, H), width: pct(rg.w, W), height: pct(rg.h, H), borderColor: color })
            map.append(d)
        }
        const addPt = p => {
            if (!p || p.x === undefined) return
            const d = RV.el('div', 'pt')
            Object.assign(d.style, { left: pct(p.x, W), top: pct(p.y, H) })
            map.append(d)
        }
        addBox(r.region, r.result === false ? '#ff6b6b' : r.pending ? '#ffd54f' : '#8fb8ff')
        addBox(r.match, '#7fd8a8')
        addPt(r.target || r.poi || (r.x !== undefined ? r : null))
    }

    // ---------------------------------------------------------------- now
    const showNow = () => {
        $('now-mod').textContent = RV.moduleName(feed.module && feed.module.name)
        const r = feed.current, text = $('now-text'), state = $('now-state')
        if (r) {
            const s = RV.status(r)
            text.textContent = RV.sentence(r)
            text.className = ''
            state.textContent = s.text
            state.className = 'st-' + s.cls
        } else {
            text.textContent = '等待 kcauto 回報…'
            text.className = 'st-muted'
            state.textContent = ''
        }
    }
    let online = false
    const tick = () => {
        $('now-since').textContent = feed.module && feed.module.at ? '本模組 ' + RV.duration(Date.now() - feed.module.at) : ''
        let t = online ? '即時' : '中斷，重新連線中…'
        if (online && feed.lastKcauto) {
            const s = Math.round((Date.now() - feed.lastKcauto) / 1000)
            t += ' · kcauto ' + (s < 2 ? '剛剛' : s < 3600 ? s + ' 秒前' : '超過 1 小時前') + '有回報'
        }
        $('conn').textContent = t
    }
    setInterval(tick, 1000)

    feed.on('reset', () => { selected = null; render(); showNow(); tick() })
    feed.on('module', () => { showNow(); tick() })
    feed.on('insert', r => { insert(r); showNow() })
    feed.on('update', r => {
        const b = rowEls.get(r.id)
        if (b) fill(b, r)
        if (r === selected) showDetail()
        if (r === feed.current) showNow()
    })
    render()
    RV.connect(feed, ok => {
        online = ok
        $('d-feed').className = 'dot ' + (ok ? 'ok' : 'bad')
        tick()
    })
}

module.exports = ({ width, height }) => `<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>kcauto 動作紀錄</title>
<style>${commonCss}${css}</style>
</head>
<body>
${body}
<script>(${clientCommon.toString()})();
(${logClient.toString()})(${Number(width)}, ${Number(height)});</script>
</body>
</html>`

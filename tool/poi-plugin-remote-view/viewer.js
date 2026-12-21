// Viewer page served at GET /: three columns (settings | game screen with
// kcauto's targets drawn on top | action list). Pointer input on the screen is
// sent to POST /api/input only in 操作 mode; the page always opens read-only.
const { commonCss, clientCommon } = require('./client-common')

const css = `
  #app { display: grid; grid-template-columns: 228px minmax(0, 1fr) 340px; height: 100%; }
  #side { border-right: 1px solid var(--line); padding: 20px 16px; display: flex; flex-direction: column; gap: 22px; overflow-y: auto; }
  #side h1 { font-size: 17px; margin: 0; }
  .sec { display: flex; flex-direction: column; gap: 10px; }
  .sec-title { font-size: 12px; font-weight: 600; color: var(--muted); }
  .conn { display: flex; align-items: center; gap: 8px; }
  .seg { display: flex; background: var(--panel); border-radius: 10px; padding: 4px; }
  .seg label { flex: 1; position: relative; }
  .seg input { position: absolute; opacity: 0; inset: 0; margin: 0; cursor: pointer; }
  .seg span { display: flex; height: 40px; align-items: center; justify-content: center; border-radius: 7px; color: var(--muted); font-weight: 500; }
  .seg input:checked + span { background: #2b3542; color: var(--text); font-weight: 600; }
  .seg input:focus-visible + span { outline: 2px solid var(--kc); }
  body.operate .seg input[value=operate]:checked + span { background: #5a3a1c; color: #ffd9b0; }
  .hint { font-size: 12px; color: var(--muted); line-height: 1.5; margin: 0; }
  body.operate .hint.ro { display: none; } body:not(.operate) .hint.op, body:not(.operate) .op-only { display: none; }
  .check { display: flex; align-items: center; gap: 10px; cursor: pointer; }
  .check input { width: 18px; height: 18px; margin: 0; accent-color: var(--kc); }
  .range { display: flex; align-items: center; gap: 10px; }
  .range input { flex: 1; accent-color: var(--kc); }
  .range output { width: 42px; text-align: right; font-variant-numeric: tabular-nums; }
  #pos { margin-top: auto; font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }

  #center { min-width: 0; min-height: 0; padding: 18px; display: flex; flex-direction: column; gap: 14px; }
  #now { display: flex; align-items: center; gap: 12px; background: var(--panel); border: 1px solid var(--line);
         border-radius: 10px; padding: 12px 16px; min-height: 52px; }
  #now-text { font-size: 17px; font-weight: 600; flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  #now-state { font-size: 13px; white-space: nowrap; }
  #now-since { font-size: 13px; color: var(--muted); white-space: nowrap; font-variant-numeric: tabular-nums; }
  #wrap { flex: 1; min-height: 0; position: relative; display: flex; align-items: center; justify-content: center;
          background: #000; border-radius: 8px; overflow: hidden; }
  #screen { max-width: 100%; max-height: 100%; user-select: none; -webkit-user-drag: none; cursor: default; }
  body.operate #screen { cursor: crosshair; touch-action: none; }
  body.operate #wrap { outline: 2px solid #b8742f; }
  #overlay { position: absolute; pointer-events: none; }
  #stream-msg { position: absolute; color: var(--muted); }

  #log { border-left: 1px solid var(--line); display: flex; flex-direction: column; min-height: 0; }
  #log-head { padding: 16px 16px 12px; display: flex; flex-direction: column; gap: 10px; border-bottom: 1px solid var(--line); }
  #log-head h2 { font-size: 15px; margin: 0; }
  #list { flex: 1; overflow-y: auto; margin: 0; padding: 4px 0 12px; list-style: none; }
  #list .grp { padding: 12px 16px 4px; font-size: 12px; font-weight: 600; color: var(--kc); }
  #list .row { padding: 7px 16px; display: grid; grid-template-columns: 16px minmax(0, 1fr) auto; gap: 4px 10px; align-items: baseline; cursor: default; }
  #list .row:hover { background: var(--sel); }
  #list .ico { text-align: center; }
  #list .what { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  #list .t { font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
  #list .res { grid-column: 2 / 4; font-size: 12px; }
  #list .row.fail .what { color: #ffb0b0; }
  .src { font-size: 11px; color: var(--muted); margin-right: 6px; }

  @media (max-width: 1000px) {
    #app { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto auto auto; height: auto; }
    #side { border-right: 0; border-bottom: 1px solid var(--line); flex-direction: row; flex-wrap: wrap; gap: 18px 28px; }
    #side h1 { width: 100%; } #pos { display: none; }
    #center { height: 70vh; } #log { border-left: 0; border-top: 1px solid var(--line); height: 70vh; }
  }
`

const body = `
<div id="app">
  <aside id="side">
    <h1>遠端控制</h1>
    <div class="sec">
      <div class="sec-title">連線狀態</div>
      <div class="conn"><span class="dot" id="d-stream"></span><span id="t-stream">畫面串流：連線中…</span></div>
      <div class="conn"><span class="dot" id="d-feed"></span><span id="t-feed">動作回報：連線中…</span></div>
      <div class="conn"><span class="dot" id="d-kc"></span><span id="t-kc">kcauto：還沒有回報</span></div>
    </div>
    <div class="sec">
      <div class="sec-title">操作模式</div>
      <div class="seg" role="radiogroup" aria-label="操作模式">
        <label><input type="radio" name="mode" value="view" checked><span>只看</span></label>
        <label><input type="radio" name="mode" value="operate"><span>操作</span></label>
      </div>
      <p class="hint ro">只看：滑鼠不會送進遊戲。kcauto 執行中請保持只看，避免搶滑鼠。</p>
      <p class="hint op">操作中：在畫面上點擊、拖曳、滾輪都會送進遊戲。</p>
      <label class="check op-only"><input type="checkbox" id="send-hover">也送出滑鼠移動</label>
    </div>
    <div class="sec">
      <div class="sec-title">遊戲畫面</div>
      <label for="opacity">畫面透明度</label>
      <div class="range"><input type="range" id="opacity" min="0" max="100" step="5" value="100"><output id="opacity-val" for="opacity">100%</output></div>
      <p class="hint">調低可以讓標記更清楚；標記本身不會變淡。</p>
    </div>
    <div class="sec">
      <div class="sec-title">畫面標記</div>
      <label class="check"><input type="checkbox" id="mk-check" checked>尋找區域</label>
      <label class="check"><input type="checkbox" id="mk-pointer" checked>點擊與拖曳</label>
      <label class="check"><input type="checkbox" id="mk-hover">滑鼠移動（也列在紀錄裡）</label>
    </div>
    <div class="sec">
      <a class="btn" id="to-log" href="/log">改看純紀錄頁（不載入畫面）</a>
    </div>
    <div id="pos">座標 —</div>
  </aside>

  <main id="center">
    <div id="now" aria-live="polite">
      <span class="pill" id="now-mod">—</span>
      <span id="now-text" class="st-muted">等待 kcauto 回報…</span>
      <span id="now-state"></span>
      <span id="now-since" title="本模組已進行"></span>
    </div>
    <div id="wrap">
      <span id="stream-msg">畫面連線中…</span>
      <img id="screen" alt="遊戲畫面" draggable="false">
      <canvas id="overlay"></canvas>
    </div>
  </main>

  <section id="log" aria-label="動作紀錄">
    <div id="log-head">
      <h2>動作紀錄</h2>
      <div class="chips" role="radiogroup" aria-label="篩選">
        <label><input type="radio" name="filter" value="all" checked><span>全部</span></label>
        <label><input type="radio" name="filter" value="pointer"><span>點擊</span></label>
        <label><input type="radio" name="filter" value="check"><span>尋找</span></label>
        <label><input type="radio" name="filter" value="fail"><span>只看失敗</span></label>
      </div>
    </div>
    <ul id="list"></ul>
  </section>
</div>
`

function viewerClient(W, H) {
    const RV = window.RV
    const $ = id => document.getElementById(id)
    const img = $('screen'), wrap = $('wrap'), canvas = $('overlay'), ctx = canvas.getContext('2d')
    const list = $('list')
    const feed = new RV.Feed()
    const tok = '?token=' + encodeURIComponent(RV.token)
    $('to-log').href = '/log' + tok

    const setConn = (name, ok, text) => {
        $('d-' + name).className = 'dot ' + (ok === null ? 'wait' : ok ? 'ok' : 'bad')
        $('t-' + name).textContent = text
    }

    // ------------------------------------------------------------ settings
    const opacity = $('opacity'), opacityVal = $('opacity-val')
    const applyOpacity = () => {
        img.style.opacity = opacity.value / 100
        opacityVal.textContent = opacity.value + '%'
        RV.store.set('opacity', Number(opacity.value))
    }
    opacity.value = RV.store.get('opacity', 100)
    opacity.addEventListener('input', applyOpacity)
    applyOpacity()

    const marks = { check: $('mk-check'), pointer: $('mk-pointer'), hover: $('mk-hover') }
    for (const [k, box] of Object.entries(marks)) {
        box.checked = RV.store.get('mark.' + k, box.checked)
        box.addEventListener('change', () => { RV.store.set('mark.' + k, box.checked); redraw(); if (k === 'hover') renderList() })
    }

    // Read-only on every page load, so opening the viewer never touches the game.
    let operate = false
    document.querySelectorAll('input[name=mode]').forEach(r => r.addEventListener('change', () => {
        operate = r.value === 'operate' && r.checked
        document.body.classList.toggle('operate', operate)
    }))
    const sendHover = $('send-hover')

    // -------------------------------------------------------------- stream
    const openStream = () => { img.src = '/stream' + tok + '&t=' + Date.now() }
    img.addEventListener('load', () => { setConn('stream', true, '畫面串流：正常'); $('stream-msg').hidden = true })
    img.addEventListener('error', () => {
        setConn('stream', false, '畫面串流：中斷，重新連線中…')
        $('stream-msg').hidden = false
        $('stream-msg').textContent = '畫面中斷，2 秒後重新連線…'
        setTimeout(openStream, 2000)
    })
    openStream()

    // --------------------------------------------------------------- input
    let chain = Promise.resolve()
    const send = events => {
        if (!operate) return
        chain = chain.then(() => fetch('/api/input', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + RV.token },
            body: JSON.stringify(events)
        }).then(async res => {
            if (!res.ok) setConn('stream', false, '送出失敗：' + ((await res.json().catch(() => ({}))).error || res.status))
        }).catch(err => setConn('stream', false, '送出失敗：' + err.message)))
    }
    const toGame = e => {
        const r = img.getBoundingClientRect()
        return {
            x: Math.round(Math.min(Math.max((e.clientX - r.left) / r.width, 0), 1) * (W - 1)),
            y: Math.round(Math.min(Math.max((e.clientY - r.top) / r.height, 0), 1) * (H - 1))
        }
    }
    const buttonName = b => (b === 1 ? 'middle' : b === 2 ? 'right' : 'left')
    let pendingMove = null, moveTimer = null, pressed = false
    const flushMove = () => { moveTimer = null; if (pendingMove) { send([{ type: 'move', ...pendingMove }]); pendingMove = null } }
    img.addEventListener('contextmenu', e => { if (operate) e.preventDefault() })
    img.addEventListener('pointerdown', e => {
        if (!operate) return
        e.preventDefault()
        img.setPointerCapture(e.pointerId)
        pressed = true
        pendingMove = null
        const p = toGame(e)
        send([{ type: 'move', ...p }, { type: 'down', ...p, button: buttonName(e.button) }])
    })
    img.addEventListener('pointermove', e => {
        const p = toGame(e)
        $('pos').textContent = '座標 ' + p.x + ', ' + p.y
        if (!operate || (!pressed && !sendHover.checked)) return
        pendingMove = p
        if (!moveTimer) moveTimer = setTimeout(flushMove, 50)
    })
    const release = e => {
        if (!pressed) return
        pressed = false
        clearTimeout(moveTimer); moveTimer = null; pendingMove = null
        send([{ type: 'up', ...toGame(e), button: buttonName(e.button) }])
    }
    img.addEventListener('pointerup', release)
    img.addEventListener('pointercancel', release)
    img.addEventListener('wheel', e => {
        if (!operate) return
        e.preventDefault()
        send([{ type: 'wheel', ...toGame(e), deltaY: e.deltaY > 0 ? 120 : -120 }])
    }, { passive: false })

    // ------------------------------------------------------------- overlay
    // Markers are drawn in game coordinates and scaled to the image on screen.
    const COLORS = { pending: '#ffd54f', hit: '#7fd8a8', miss: '#ff6b6b', poi: '#f0a050', viewer: '#6be0e0', kcauto: '#8fb8ff' }
    let markers = [], cursor = null, highlight = null, frameRequested = false
    const redraw = () => { if (!frameRequested) { frameRequested = true; requestAnimationFrame(draw) } }
    const layout = () => {
        const r = img.getBoundingClientRect(), w = wrap.getBoundingClientRect()
        const dpr = window.devicePixelRatio || 1
        canvas.style.left = (r.left - w.left) + 'px'
        canvas.style.top = (r.top - w.top) + 'px'
        canvas.style.width = r.width + 'px'
        canvas.style.height = r.height + 'px'
        canvas.width = Math.round(r.width * dpr)
        canvas.height = Math.round(r.height * dpr)
        redraw()
    }
    new ResizeObserver(layout).observe(img)
    window.addEventListener('resize', layout)

    const addMarker = m => {
        m.born = performance.now()
        markers.push(m)
        if (markers.length > 60) markers.shift()
        redraw()
        return m
    }
    const label = (text, x, y, color) => {
        ctx.font = 'bold 15px Inter, "Noto Sans TC", sans-serif'
        const w = ctx.measureText(text).width + 10
        const lx = Math.min(Math.max(x, 0), W - w), ly = Math.max(y, 20)
        ctx.fillStyle = 'rgba(0,0,0,0.8)'
        ctx.fillRect(lx, ly - 18, w, 21)
        ctx.fillStyle = color
        ctx.fillText(text, lx + 5, ly - 3)
    }
    const drawRegion = (r, color, dashed, width) => {
        ctx.save()
        ctx.strokeStyle = color
        ctx.lineWidth = width || 2
        if (dashed) ctx.setLineDash([8, 5])
        ctx.strokeRect(r.x + 0.5, r.y + 0.5, r.w - 1, r.h - 1)
        ctx.restore()
    }
    const drawCross = (p, color, radius) => {
        ctx.strokeStyle = color
        ctx.lineWidth = 3
        ctx.beginPath()
        ctx.arc(p.x, p.y, radius, 0, Math.PI * 2)
        ctx.moveTo(p.x - radius - 6, p.y); ctx.lineTo(p.x + radius + 6, p.y)
        ctx.moveTo(p.x, p.y - radius - 6); ctx.lineTo(p.x, p.y + radius + 6)
        ctx.stroke()
    }
    const drawArrow = (a, b, color) => {
        const angle = Math.atan2(b.y - a.y, b.x - a.x)
        ctx.strokeStyle = color; ctx.fillStyle = color; ctx.lineWidth = 3
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke()
        ctx.beginPath()
        ctx.moveTo(b.x, b.y)
        ctx.lineTo(b.x - 14 * Math.cos(angle - 0.4), b.y - 14 * Math.sin(angle - 0.4))
        ctx.lineTo(b.x - 14 * Math.cos(angle + 0.4), b.y - 14 * Math.sin(angle + 0.4))
        ctx.closePath(); ctx.fill()
    }
    const drawMarker = (m, t) => {
        const age = t - m.born
        if (m.life !== Infinity && age >= m.life) return false
        if (!marks[m.group].checked) return true
        ctx.globalAlpha = m.life === Infinity ? 1 : Math.min(1, Math.max(0.1, (1 - age / m.life) / 0.4))
        switch (m.kind) {
            case 'check': {
                const color = m.result === undefined ? COLORS.pending : m.result ? COLORS.hit : COLORS.miss
                if (m.region) drawRegion(m.region, color, m.result === undefined)
                if (m.match) drawRegion(m.match, COLORS.hit, false, 3)
                const r = m.match || m.region
                if (r && m.text) label(m.text, r.x, r.y - 2, color)
                break
            }
            case 'target': {
                if (m.region) drawRegion(m.region, m.color, true)
                if (m.point) drawCross(m.point, m.color, 10)
                if (m.point && m.end) drawArrow(m.point, m.end, m.color)
                const r = m.region || (m.point && { x: m.point.x + 14, y: m.point.y - 14 })
                if (r && m.text) label(m.text, r.x, r.y - 2, m.color)
                break
            }
            case 'press': {
                if (m.end) drawArrow(m.point, m.end, m.color)
                if (m.done) {
                    ctx.strokeStyle = m.color; ctx.lineWidth = 3
                    ctx.beginPath()
                    ctx.arc(m.point.x, m.point.y, 8 + 40 * Math.min(age / m.life, 1), 0, Math.PI * 2)
                    ctx.stroke()
                } else {
                    drawCross(m.point, m.color, 8 + 4 * Math.sin(age / 80))
                }
                if (m.text) label(m.text, m.point.x + 16, m.point.y - 16, m.color)
                break
            }
            case 'scroll':
                drawArrow(m.point, { x: m.point.x, y: m.point.y + (m.down ? 50 : -50) }, m.color)
                break
        }
        ctx.globalAlpha = 1
        return true
    }
    const draw = () => {
        frameRequested = false
        const t = performance.now()
        ctx.setTransform(canvas.width / W, 0, 0, canvas.height / H, 0, 0)
        ctx.clearRect(0, 0, W, H)
        markers = markers.filter(m => drawMarker(m, t))
        if (cursor && marks.pointer.checked) {
            ctx.fillStyle = COLORS.poi
            ctx.beginPath(); ctx.arc(cursor.x, cursor.y, 4, 0, Math.PI * 2); ctx.fill()
        }
        if (highlight) {
            const r = highlight.match || highlight.region
            if (r) drawRegion(r, '#fff', false, 3)
            const p = highlight.target || highlight.poi || (highlight.x !== undefined ? highlight : null)
            if (p && p.x !== undefined) drawCross(p, '#fff', 12)
        }
        if (markers.length) redraw()
    }

    // Raw events drive the markers; the Feed drives the list.
    const pendingChecks = []
    const pressBySeq = new Map()
    let lastPointerIntent = null
    const onRaw = e => {
        if (e.type === 'capture') return
        if (e.source === 'kcauto') {
            if (e.type === 'module' || e.type === 'note') return
            if (RV.CHECKS.includes(e.type)) {
                for (let i = pendingChecks.length - 1; i >= 0; i--) {
                    if (pendingChecks[i].asset === e.asset) { pendingChecks[i].life = 0; pendingChecks.splice(i, 1) }
                }
                const done = e.result !== undefined
                const m = addMarker({ kind: 'check', group: 'check', region: e.region, match: e.match, result: e.result,
                    asset: e.asset, text: RV.asset(e.asset), life: done ? 1500 : 10000 })
                if (!done) pendingChecks.push(m)
            } else if (e.region || e.target) {
                lastPointerIntent = e
                addMarker({ kind: 'target', group: e.type === 'hover' ? 'hover' : 'pointer', region: e.region, point: e.target,
                    end: e.end, color: COLORS.kcauto, text: RV.verb(e.type) + ' ' + RV.target(e), life: 2000 })
            }
            return
        }
        if (e.source === 'poi') {
            if (e.phase === 'start' && e.x !== undefined) cursor = e.end || { x: e.x, y: e.y }
            const group = e.type === 'hover' ? 'hover' : 'pointer'
            if (e.phase === 'start' && (e.type === 'click' || e.type === 'drag')) {
                const intent = lastPointerIntent && Date.now() - lastPointerIntent.at < 1500 ? lastPointerIntent : null
                pressBySeq.set(e.seq, addMarker({ kind: 'press', group, point: { x: e.x, y: e.y }, end: e.end, color: COLORS.poi,
                    text: intent ? RV.target(intent) : '', life: Infinity }))
            } else if (e.phase === 'start' && e.type === 'scroll') {
                addMarker({ kind: 'scroll', group, point: { x: e.x, y: e.y }, down: e.deltaY > 0, color: COLORS.poi, life: 1000 })
            } else if (e.phase === 'end' && pressBySeq.has(e.ref)) {
                const m = pressBySeq.get(e.ref)
                pressBySeq.delete(e.ref)
                m.done = true; m.born = performance.now(); m.life = 700
                if (e.error) m.color = COLORS.miss
            }
            redraw()
            return
        }
        if (e.source === 'viewer' && e.type === 'down') {
            addMarker({ kind: 'press', group: 'pointer', point: { x: e.x, y: e.y }, color: COLORS.viewer, done: true, life: 700 })
        }
    }

    // ------------------------------------------------------------- now bar
    const showNow = () => {
        $('now-mod').textContent = RV.moduleName(feed.module && feed.module.name)
        const r = feed.current
        const text = $('now-text'), state = $('now-state')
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
    const tick = () => {
        $('now-since').textContent = feed.module && feed.module.at ? RV.duration(Date.now() - feed.module.at) : ''
        if (feed.lastKcauto) {
            const s = Math.round((Date.now() - feed.lastKcauto) / 1000)
            setConn('kc', s < 60 ? true : null, 'kcauto：' + (s < 2 ? '剛剛' : s < 3600 ? s + ' 秒前' : '超過 1 小時前') + '有回報')
        }
    }
    setInterval(tick, 1000)

    // ---------------------------------------------------------------- list
    const filterOf = () => document.querySelector('input[name=filter]:checked').value
    document.querySelectorAll('input[name=filter]').forEach(r => r.addEventListener('change', () => renderList()))
    const visible = r => {
        if (RV.isHover(r) && !marks.hover.checked) return false
        const f = filterOf()
        if (f === 'pointer') return RV.kind(r) === 'pointer'
        if (f === 'check') return RV.kind(r) === 'check'
        if (f === 'fail') return RV.isFail(r)
        return true
    }
    const icon = r => {
        const s = RV.status(r)
        if (s.cls === 'ok' && RV.kind(r) === 'check') return ['✓', 'st-ok']
        if (s.cls === 'bad') return ['✗', 'st-bad']
        if (s.cls === 'wait') return ['…', 'st-wait']
        return ['●', RV.kind(r) === 'pointer' ? 'st-run' : 'st-muted']
    }
    const rowEls = new Map()
    const fillRow = (li, r) => {
        li.textContent = ''
        const [ch, cls] = icon(r)
        li.className = 'row' + (RV.isFail(r) ? ' fail' : '')
        li.append(RV.el('span', 'ico ' + cls, ch))
        const what = RV.el('span', 'what')
        if (r.source !== 'kcauto') what.append(RV.el('span', 'src', RV.SOURCES[r.source] || r.source))
        what.append(RV.verb(r.type) + ' ' + RV.target(r))
        li.append(what, RV.el('span', 't', RV.time(r.at)))
        const s = RV.status(r)
        if (s.text) li.append(RV.el('span', 'res st-' + s.cls, s.text))
        li.title = RV.sentence(r) + (r.region ? '\n區域 ' + RV.box(r.region) : '')
    }
    const makeRow = r => {
        const li = RV.el('li')
        fillRow(li, r)
        li.addEventListener('mouseenter', () => { highlight = r; redraw() })
        li.addEventListener('mouseleave', () => { highlight = null; redraw() })
        rowEls.set(r.id, li)
        return li
    }
    const groupHeader = r => RV.el('li', 'grp', RV.moduleName(r.mod) + ' · ' + RV.time(r.at).slice(0, 5))
    let topMod
    const renderList = () => {
        list.textContent = ''
        rowEls.clear()
        topMod = undefined
        let lastMod
        const shown = feed.rows.filter(visible)
        for (let i = shown.length - 1; i >= 0; i--) {
            const r = shown[i]
            if (i === shown.length - 1 || r.mod !== lastMod) {
                list.append(groupHeader(r))
                lastMod = r.mod
                if (topMod === undefined) topMod = r.mod
            }
            list.append(makeRow(r))
        }
        if (!shown.length) list.append(RV.el('li', 'empty', feed.rows.length ? '沒有符合篩選的動作' : '還沒有動作'))
    }
    const insertRow = r => {
        if (!visible(r)) return
        const empty = list.querySelector('.empty')
        if (empty) { empty.remove(); topMod = undefined }
        const li = makeRow(r)
        if (list.firstChild && topMod === r.mod) list.firstChild.after(li)
        else { list.prepend(li); list.prepend(groupHeader(r)); topMod = r.mod }
        while (list.children.length > 400) list.lastChild.remove()
    }

    feed.on('reset', () => { renderList(); showNow(); tick() })
    feed.on('module', () => { showNow(); tick() })
    feed.on('insert', r => { insertRow(r); showNow() })
    feed.on('update', r => {
        const li = rowEls.get(r.id)
        if (li) fillRow(li, r)
        else if (filterOf() === 'fail' && RV.isFail(r)) renderList()
        if (r === feed.current) showNow()
    })
    renderList()

    RV.connect(feed, ok => setConn('feed', ok, ok ? '動作回報：即時' : '動作回報：中斷，重新連線中…'), onRaw)
}

module.exports = ({ width, height }) => `<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>poi 遠端控制</title>
<style>${commonCss}${css}</style>
</head>
<body>
${body}
<script>(${clientCommon.toString()})();
(${viewerClient.toString()})(${Number(width)}, ${Number(height)});</script>
</body>
</html>`

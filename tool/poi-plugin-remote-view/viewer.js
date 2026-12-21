// Viewer page served at GET /. It shows /stream, maps pointer events on the
// image to game coordinates for POST /api/input, and draws what kcauto is
// doing (from the /ws activity feed) on top of the image.
module.exports = ({ width, height }) => `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>poi Remote View</title>
<style>
  html, body { margin: 0; height: 100%; background: #111; color: #ccc; font: 13px sans-serif; }
  body { display: flex; flex-direction: column; }
  #bar { padding: 6px 10px; display: flex; gap: 16px; align-items: center; flex-wrap: wrap; }
  #main { flex: 1; display: flex; min-height: 0; }
  #wrap { flex: 1; position: relative; display: flex; align-items: center; justify-content: center; min-width: 0; }
  #screen { max-width: 100%; max-height: 100%; aspect-ratio: ${width} / ${height};
            user-select: none; -webkit-user-drag: none; touch-action: none; cursor: crosshair; }
  #overlay { position: absolute; pointer-events: none; }
  body.readonly #screen { cursor: default; touch-action: auto; }
  #ro-note { color: #ffb36b; }
  body:not(.readonly) #ro-note { display: none; }
  .err { color: #ff8a80; }
  .ok { color: #7fd17f; }
  #now { padding: 4px 10px 6px; font-size: 15px; color: #fff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  #now .module { color: #8ab4ff; margin-right: 12px; }
  #now .idle { color: #777; }
  #panel { width: 340px; display: flex; flex-direction: column; border-left: 1px solid #333; min-height: 0; }
  body.nopanel #panel { display: none; }
  #filters { padding: 6px 8px; display: flex; gap: 10px; flex-wrap: wrap; border-bottom: 1px solid #333; }
  #list { flex: 1; overflow-y: auto; margin: 0; padding: 0; list-style: none; font: 12px monospace; }
  #list li { padding: 2px 8px; border-bottom: 1px solid #1d1d1d; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  #list li:hover { background: #222; }
  #list .t { color: #777; }
  #list .src { display: inline-block; width: 14px; text-align: center; border-radius: 3px; margin: 0 4px; color: #000; }
  #list .src-kcauto { background: #8ab4ff; }
  #list .src-poi { background: #ffb36b; }
  #list .src-viewer { background: #6be0e0; }
  button { background: #222; color: #ccc; border: 1px solid #555; border-radius: 4px; padding: 2px 8px; }
</style>
</head>
<body class="readonly">
<div id="bar">
  <span id="state">connecting…</span>
  <span id="feed">activity: connecting…</span>
  <label><input type="checkbox" id="readonly" checked> read-only</label>
  <label><input type="checkbox" id="hover" checked> send hover</label>
  <label><input type="checkbox" id="marks" checked> show targets</label>
  <button id="toggle-panel">activity list</button>
  <span id="ro-note">view only: no mouse input is sent to the game</span>
  <span id="pos"></span>
</div>
<div id="now"><span class="idle">waiting for kcauto…</span></div>
<div id="main">
  <div id="wrap"><img id="screen" alt="game screen" draggable="false"><canvas id="overlay"></canvas></div>
  <div id="panel">
    <div id="filters">
      <label><input type="checkbox" data-filter="check" checked> checks</label>
      <label><input type="checkbox" data-filter="hover"> hover</label>
      <label><input type="checkbox" data-filter="poi" checked> poi input</label>
      <label><input type="checkbox" data-filter="viewer" checked> viewer</label>
    </div>
    <ul id="list"></ul>
  </div>
</div>
<script>
(() => {
  const W = ${width}, H = ${height}
  const token = new URLSearchParams(location.search).get('token') || ''
  const $ = id => document.getElementById(id)
  const img = $('screen'), canvas = $('overlay'), ctx = canvas.getContext('2d')
  const state = $('state'), feed = $('feed'), pos = $('pos'), now = $('now'), list = $('list')
  const hover = $('hover'), readonly = $('readonly'), marks = $('marks')

  // Read-only is on at every page load, so opening the viewer never touches the game.
  const isReadonly = () => readonly.checked
  const syncReadonly = () => {
    document.body.classList.toggle('readonly', isReadonly())
    hover.disabled = isReadonly()
  }
  readonly.addEventListener('change', syncReadonly)
  syncReadonly()

  const setState = (el, text, cls) => { el.textContent = text; el.className = cls || '' }

  // Reconnect the MJPEG stream when it drops (poi restart, network hiccup).
  const openStream = () => { img.src = '/stream?token=' + encodeURIComponent(token) + '&t=' + Date.now() }
  img.addEventListener('load', () => setState(state, 'streaming'))
  img.addEventListener('error', () => { setState(state, 'stream lost, retrying…', 'err'); setTimeout(openStream, 2000) })
  openStream()

  // ---------------------------------------------------------------- input
  // Requests go out one at a time so the server sees events in order.
  let chain = Promise.resolve()
  const send = events => {
    if (isReadonly()) return
    chain = chain.then(() => fetch('/api/input', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
      body: JSON.stringify(events)
    }).then(async res => {
      if (!res.ok) setState(state, 'input failed: ' + ((await res.json().catch(() => ({}))).error || res.status), 'err')
    }).catch(err => setState(state, 'input failed: ' + err.message, 'err')))
  }

  const toGame = e => {
    const r = img.getBoundingClientRect()
    return {
      x: Math.round(Math.min(Math.max((e.clientX - r.left) / r.width, 0), 1) * (W - 1)),
      y: Math.round(Math.min(Math.max((e.clientY - r.top) / r.height, 0), 1) * (H - 1))
    }
  }
  const buttonName = b => (b === 1 ? 'middle' : b === 2 ? 'right' : 'left')

  // Coalesce pointer moves: at most one every 50 ms, always the latest point.
  let pendingMove = null, moveTimer = null, pressed = false
  const flushMove = () => {
    moveTimer = null
    if (pendingMove) { send([{ type: 'move', ...pendingMove }]); pendingMove = null }
  }

  img.addEventListener('contextmenu', e => e.preventDefault())
  img.addEventListener('pointerdown', e => {
    if (isReadonly()) return
    e.preventDefault()
    img.setPointerCapture(e.pointerId)
    pressed = true
    pendingMove = null
    const p = toGame(e)
    send([{ type: 'move', ...p }, { type: 'down', ...p, button: buttonName(e.button) }])
  })
  img.addEventListener('pointermove', e => {
    const p = toGame(e)
    pos.textContent = p.x + ', ' + p.y
    if (isReadonly() || (!pressed && !hover.checked)) return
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
    if (isReadonly()) return
    e.preventDefault()
    send([{ type: 'wheel', ...toGame(e), deltaY: e.deltaY > 0 ? 120 : -120 }])
  }, { passive: false })

  // ------------------------------------------------------------- overlay
  // Markers are drawn in game coordinates and scaled to the image on screen.
  const COLORS = { pending: '#ffd54f', hit: '#7fd17f', miss: '#ff6e6e', poi: '#ffb36b', viewer: '#6be0e0', kcauto: '#8ab4ff' }
  const CHECKS = ['find', 'exists', 'wait', 'wait_vanish']
  let markers = []
  let cursor = null          // last pointer position kcauto sent to poi
  let lastIntent = null      // last kcauto event other than a module change
  let moduleInfo = null      // last kcauto module change
  let highlight = null       // event of the list row under the mouse
  let frameRequested = false

  const redraw = () => {
    if (!frameRequested) { frameRequested = true; requestAnimationFrame(draw) }
  }

  const layout = () => {
    const r = img.getBoundingClientRect(), w = $('wrap').getBoundingClientRect()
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
    ctx.font = 'bold 14px sans-serif'
    const w = ctx.measureText(text).width + 8
    const lx = Math.min(Math.max(x, 0), W - w), ly = Math.max(y, 18)
    ctx.fillStyle = 'rgba(0,0,0,0.75)'
    ctx.fillRect(lx, ly - 16, w, 18)
    ctx.fillStyle = color
    ctx.fillText(text, lx + 4, ly - 3)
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
    ctx.lineWidth = 2
    ctx.beginPath()
    ctx.arc(p.x, p.y, radius, 0, Math.PI * 2)
    ctx.moveTo(p.x - radius - 6, p.y); ctx.lineTo(p.x + radius + 6, p.y)
    ctx.moveTo(p.x, p.y - radius - 6); ctx.lineTo(p.x, p.y + radius + 6)
    ctx.stroke()
  }

  const drawArrow = (a, b, color) => {
    const angle = Math.atan2(b.y - a.y, b.x - a.x)
    ctx.strokeStyle = color
    ctx.fillStyle = color
    ctx.lineWidth = 3
    ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke()
    ctx.beginPath()
    ctx.moveTo(b.x, b.y)
    ctx.lineTo(b.x - 14 * Math.cos(angle - 0.4), b.y - 14 * Math.sin(angle - 0.4))
    ctx.lineTo(b.x - 14 * Math.cos(angle + 0.4), b.y - 14 * Math.sin(angle + 0.4))
    ctx.closePath(); ctx.fill()
  }

  const drawMarker = (m, t) => {
    const age = t - m.born
    const alive = m.life === Infinity || age < m.life
    if (!alive) return false
    // full strength for most of its life, then fade out
    ctx.globalAlpha = m.life === Infinity ? 1 : Math.min(1, Math.max(0.1, (1 - age / m.life) / 0.4))
    switch (m.kind) {
      case 'check': {    // kcauto looking for an asset in a region
        const color = m.result === undefined ? COLORS.pending : m.result ? COLORS.hit : COLORS.miss
        if (m.region) drawRegion(m.region, color, m.result === undefined)
        if (m.match) drawRegion(m.match, COLORS.hit, false, 3)
        const r = m.match || m.region
        if (r && m.text) label(m.text, r.x, r.y - 2, color)
        break
      }
      case 'target': {   // kcauto about to click / hover / drag here
        if (m.region) drawRegion(m.region, m.color, true)
        if (m.point) drawCross(m.point, m.color, 10)
        if (m.point && m.end) drawArrow(m.point, m.end, m.color)
        const r = m.region || (m.point && { x: m.point.x + 14, y: m.point.y - 14 })
        if (r && m.text) label(m.text, r.x, r.y - 2, m.color)
        break
      }
      case 'press': {    // poi input in progress, then a ripple when it ends
        if (m.end) drawArrow(m.point, m.end, m.color)
        if (m.done) {
          ctx.strokeStyle = m.color
          ctx.lineWidth = 3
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
    if (!marks.checked) return
    markers = markers.filter(m => drawMarker(m, t))
    if (cursor) {
      ctx.fillStyle = COLORS.poi
      ctx.beginPath(); ctx.arc(cursor.x, cursor.y, 4, 0, Math.PI * 2); ctx.fill()
    }
    if (highlight) {
      const r = highlight.match || highlight.region
      if (r) drawRegion(r, '#fff', false, 3)
      const p = highlight.target || (highlight.x !== undefined ? highlight : null)
      if (p) drawCross(p, '#fff', 12)
    }
    if (markers.length) redraw()
  }
  marks.addEventListener('change', redraw)

  // ---------------------------------------------------------------- feed
  const verb = e => (e.type === 'wait_vanish' ? 'wait gone' : e.type)
  const describe = e => {
    const parts = []
    if (e.source === 'kcauto') {
      if (e.type === 'module') return (e.name || '') + (e.text ? ' · ' + e.text : '')
      if (e.asset) parts.push(e.asset)
      if (e.name) parts.push(e.name)
      if (e.text) parts.push(e.text)
      if (e.cached) parts.push('(cached)')
      if (e.count !== undefined) parts.push('×' + e.count)
    } else if (e.phase === 'end') {
      parts.push(e.error ? 'failed: ' + e.error : 'done')
    }
    if (e.x !== undefined) parts.push('@' + e.x + ',' + e.y)
    if (e.target) parts.push('@' + e.target.x + ',' + e.target.y)
    if (e.end) parts.push('→ ' + e.end.x + ',' + e.end.y)
    if (e.deltaY !== undefined) parts.push(e.deltaY > 0 ? 'down' : 'up')
    return parts.join(' ')
  }
  const mark = e => (e.result === true ? ' ✓' : e.result === false ? ' ✗' : '')

  const showNow = () => {
    now.innerHTML = ''
    if (moduleInfo) {
      const m = document.createElement('span')
      m.className = 'module'
      m.textContent = '[' + (moduleInfo.name || '') + ']' + (moduleInfo.text ? ' ' + moduleInfo.text : '')
      now.appendChild(m)
    }
    const s = document.createElement('span')
    if (lastIntent) {
      const waiting = CHECKS.includes(lastIntent.type) && lastIntent.result === undefined
      s.textContent = verb(lastIntent) + ' ' + describe(lastIntent) + mark(lastIntent) + (waiting ? ' …' : '')
      s.className = lastIntent.result === false ? 'err' : lastIntent.result === true ? 'ok' : ''
    } else {
      s.textContent = 'waiting for kcauto…'
      s.className = 'idle'
    }
    now.appendChild(s)
  }

  const filters = {}
  document.querySelectorAll('[data-filter]').forEach(el => {
    filters[el.dataset.filter] = el
    el.addEventListener('change', () => renderList())
  })
  const visible = e => {
    if (e.type === 'hover') return filters.hover.checked
    if (e.source === 'kcauto' && CHECKS.includes(e.type)) return filters.check.checked
    if (e.source === 'poi') return filters.poi.checked
    if (e.source === 'viewer') return filters.viewer.checked
    return true
  }

  let events = []
  const row = e => {
    const li = document.createElement('li')
    const src = { kcauto: 'K', poi: 'P', viewer: 'V' }[e.source] || '?'
    li.innerHTML = '<span class="t"></span><span class="src src-' + e.source + '">' + src + '</span><b></b> <span></span>'
    li.children[0].textContent = new Date(e.at).toLocaleTimeString('en-GB')
    li.children[2].textContent = verb(e)
    li.children[3].textContent = describe(e) + mark(e) + (e.ms !== undefined ? ' ' + e.ms + 'ms' : '')
    if (e.result === false || e.error) li.classList.add('err')
    li.title = li.textContent
    li.addEventListener('mouseenter', () => { highlight = e; redraw() })
    li.addEventListener('mouseleave', () => { highlight = null; redraw() })
    return li
  }
  const renderList = () => {
    list.innerHTML = ''
    for (let i = events.length - 1; i >= 0; i--) if (visible(events[i])) list.appendChild(row(events[i]))
  }
  const pushRow = e => {
    events.push(e)
    if (events.length > 300) events.shift()
    if (!visible(e)) return
    list.insertBefore(row(e), list.firstChild)
    while (list.children.length > 300) list.removeChild(list.lastChild)
  }

  // A waiting check stays on screen until its result arrives (or 10 s).
  const pendingChecks = []
  const pressBySeq = new Map()

  const onEvent = (e, live) => {
    if (e.type === 'capture') return
    pushRow(e)
    if (!live) return

    if (e.source === 'kcauto') {
      if (e.type === 'module') { moduleInfo = e; showNow(); return }
      lastIntent = e
      showNow()
      if (CHECKS.includes(e.type)) {
        for (let i = pendingChecks.length - 1; i >= 0; i--) {
          if (pendingChecks[i].asset === e.asset) { pendingChecks[i].life = 0; pendingChecks.splice(i, 1) }
        }
        const done = e.result !== undefined
        const m = addMarker({ kind: 'check', region: e.region, match: e.match, result: e.result,
          asset: e.asset, text: e.asset, life: done ? 1500 : 10000 })
        if (!done) pendingChecks.push(m)
      } else if (e.type !== 'note' && (e.region || e.target)) {
        addMarker({ kind: 'target', region: e.region, point: e.target, end: e.end, color: COLORS.kcauto,
          text: verb(e) + (e.asset || e.name ? ' ' + (e.asset || e.name) : ''), life: 2000 })
      }
      return
    }

    if (e.source === 'poi') {
      if (e.phase === 'start' && e.x !== undefined) cursor = e.end || { x: e.x, y: e.y }
      if (e.phase === 'start' && (e.type === 'click' || e.type === 'drag')) {
        // label the press with what kcauto said it was about to click
        const intent = lastIntent && Date.now() - lastIntent.at < 1500 && !CHECKS.includes(lastIntent.type) ? lastIntent : null
        pressBySeq.set(e.seq, addMarker({ kind: 'press', point: { x: e.x, y: e.y }, end: e.end, color: COLORS.poi,
          text: intent ? (intent.asset || intent.name || intent.text || '') : '', life: Infinity }))
      } else if (e.phase === 'start' && e.type === 'scroll') {
        addMarker({ kind: 'scroll', point: { x: e.x, y: e.y }, down: e.deltaY > 0, color: COLORS.poi, life: 1000 })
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
      addMarker({ kind: 'press', point: { x: e.x, y: e.y }, color: COLORS.viewer, done: true, life: 700 })
    }
  }

  // Activity feed over WebSocket; reconnects every 2 s while poi is away.
  const openFeed = () => {
    const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host +
      '/ws?token=' + encodeURIComponent(token))
    ws.onopen = () => setState(feed, 'activity: live', 'ok')
    ws.onmessage = msg => {
      const data = JSON.parse(msg.data)
      if (data.type === 'hello') {
        events = []
        data.backlog.forEach(e => onEvent(e, false))
        moduleInfo = data.module
        lastIntent = data.backlog.filter(e => e.source === 'kcauto' && e.type !== 'module').pop() || null
        renderList()
        showNow()
      } else if (data.type === 'activity') {
        onEvent(data.event, true)
      }
    }
    ws.onclose = () => { setState(feed, 'activity: offline, retrying…', 'err'); setTimeout(openFeed, 2000) }
  }
  openFeed()

  $('toggle-panel').addEventListener('click', () => { document.body.classList.toggle('nopanel'); layout() })
})()
</script>
</body>
</html>`

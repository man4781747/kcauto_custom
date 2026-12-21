// Viewer page served at GET /. It shows /stream and maps pointer events on the
// image to game coordinates for POST /api/input.
module.exports = ({ width, height }) => `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>poi Remote View</title>
<style>
  html, body { margin: 0; height: 100%; background: #111; color: #ccc; font: 13px sans-serif; }
  body { display: flex; flex-direction: column; }
  #bar { padding: 6px 10px; display: flex; gap: 16px; align-items: center; }
  #wrap { flex: 1; display: flex; align-items: center; justify-content: center; min-height: 0; }
  #screen { max-width: 100%; max-height: 100%; aspect-ratio: ${width} / ${height};
            user-select: none; -webkit-user-drag: none; touch-action: none; cursor: crosshair; }
  body.readonly #screen { cursor: default; touch-action: auto; }
  #ro-note { color: #ffb36b; }
  body:not(.readonly) #ro-note { display: none; }
  #state.err { color: #ff8a80; }
</style>
</head>
<body class="readonly">
<div id="bar">
  <span id="state">connecting…</span>
  <label><input type="checkbox" id="readonly" checked> read-only</label>
  <label><input type="checkbox" id="hover" checked> send hover</label>
  <span id="ro-note">view only: no mouse input is sent to the game</span>
  <span id="pos"></span>
</div>
<div id="wrap"><img id="screen" alt="game screen" draggable="false"></div>
<script>
(() => {
  const W = ${width}, H = ${height}
  const token = new URLSearchParams(location.search).get('token') || ''
  const img = document.getElementById('screen')
  const state = document.getElementById('state')
  const pos = document.getElementById('pos')
  const hover = document.getElementById('hover')
  const readonly = document.getElementById('readonly')

  // Read-only is on at every page load, so opening the viewer never touches the game.
  const isReadonly = () => readonly.checked
  const syncReadonly = () => {
    document.body.classList.toggle('readonly', isReadonly())
    hover.disabled = isReadonly()
  }
  readonly.addEventListener('change', syncReadonly)
  syncReadonly()

  const setState = (text, err) => { state.textContent = text; state.className = err ? 'err' : '' }

  // Reconnect the MJPEG stream when it drops (poi restart, network hiccup).
  const openStream = () => { img.src = '/stream?token=' + encodeURIComponent(token) + '&t=' + Date.now() }
  img.addEventListener('load', () => setState('streaming'))
  img.addEventListener('error', () => { setState('stream lost, retrying…', true); setTimeout(openStream, 2000) })
  openStream()

  // Requests go out one at a time so the server sees events in order.
  let chain = Promise.resolve()
  const send = events => {
    if (isReadonly()) return
    chain = chain.then(() => fetch('/api/input', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
      body: JSON.stringify(events)
    }).then(async res => {
      if (!res.ok) setState('input failed: ' + ((await res.json().catch(() => ({}))).error || res.status), true)
    }).catch(err => setState('input failed: ' + err.message, true)))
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
})()
</script>
</body>
</html>`

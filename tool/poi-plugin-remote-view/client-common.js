// Shared parts of the two pages (/ and /log): theme CSS and the browser-side
// feed model. clientCommon runs in the browser: the pages inline it with
// Function.prototype.toString, so it must not use anything from Node.

const commonCss = `
  :root { color-scheme: dark; --bg: #0d1014; --panel: #141920; --line: #232a33; --line2: #333c48;
          --text: #e6e8eb; --muted: #a4adb8; --kc: #8fb8ff; --kc-bg: #1c2a40;
          --ok: #7fd8a8; --bad: #ff9b9b; --bad-bg: #1d1517; --wait: #ffd54f; --run: #f4b870; --sel: #18202b; }
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; background: var(--bg); color: var(--text);
               font: 14px Inter, 'Noto Sans TC', 'Microsoft JhengHei', 'PingFang TC', system-ui, sans-serif; }
  a { color: var(--kc); } a:hover { color: #c2d8ff; }
  button, input { font: inherit; color: inherit; }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #5b6470; flex-shrink: 0; }
  .dot.ok { background: #4cc38a; } .dot.bad { background: #ff6b6b; } .dot.wait { background: var(--wait); }
  .pill { font-size: 13px; font-weight: 600; padding: 3px 10px; border-radius: 999px; background: var(--kc-bg);
          color: var(--kc); white-space: nowrap; }
  .chips { display: flex; gap: 6px; flex-wrap: wrap; }
  .chips label { position: relative; }
  .chips input { position: absolute; opacity: 0; inset: 0; margin: 0; cursor: pointer; }
  .chips span { display: inline-flex; align-items: center; height: 34px; padding: 0 12px; border-radius: 999px;
                border: 1px solid var(--line2); color: var(--muted); font-size: 13px; font-weight: 500; }
  .chips input:checked + span { background: #2b3542; border-color: #2b3542; color: var(--text); }
  .chips input:focus-visible + span { outline: 2px solid var(--kc); outline-offset: 2px; }
  .btn { height: 36px; padding: 0 14px; border-radius: 8px; border: 1px solid var(--line2); background: var(--panel);
         cursor: pointer; white-space: nowrap; display: inline-flex; align-items: center; text-decoration: none; color: var(--text); }
  .btn:hover { border-color: #4a5463; color: var(--text); }
  .st-ok { color: var(--ok); } .st-bad { color: var(--bad); } .st-wait { color: var(--wait); }
  .st-run { color: var(--run); } .st-muted { color: var(--muted); }
  .empty { padding: 24px 16px; color: var(--muted); text-align: center; }
`

function clientCommon() {
    const token = new URLSearchParams(location.search).get('token') || ''

    const MODULES = {
        starting: '啟動中', initializing: '初始化', expedition: '遠征', factory: '工廠', pvp: '演習',
        combat: '出擊', repair: '入渠', ship_rotation: '換船', scheduler: '排程', idle: '待機',
        sleeping: '休眠', recovering: '恢復中', stopped: '已停止'
    }
    const VERBS = {
        find: '尋找', exists: '檢查', wait: '等待', wait_vanish: '等待消失', click: '點擊', hover: '移到',
        drag: '拖曳', scroll: '捲動', note: '備註', refresh: '重新整理', down: '按下', wheel: '滾輪'
    }
    const SOURCES = { kcauto: 'kcauto', poi: 'poi', viewer: '網頁' }
    const CHECKS = ['find', 'exists', 'wait', 'wait_vanish']
    const POINTER = ['click', 'drag', 'scroll', 'hover']
    const MAX_ROWS = 300
    const PAIR_MS = 1500

    const moduleName = n => (n ? MODULES[String(n).toLowerCase()] || n : '—')
    const verb = t => VERBS[t] || t
    const pad = n => String(n).padStart(2, '0')
    const time = at => { const d = new Date(at); return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds()) }
    const timeMs = at => time(at) + '.' + String(new Date(at).getMilliseconds()).padStart(3, '0')
    const asset = a => (a ? String(a).replace(/\.png$/i, '') : '')
    const xy = p => (p ? p.x + ', ' + p.y : '')
    const box = r => (r ? r.x + ', ' + r.y + ' · ' + r.w + '×' + r.h : '')
    const secs = ms => (ms < 1000 ? ms + ' ms' : (ms / 1000).toFixed(1) + ' 秒')
    const duration = ms => {
        const s = Math.max(0, Math.floor(ms / 1000))
        return s < 3600 ? Math.floor(s / 60) + ':' + pad(s % 60) : Math.floor(s / 3600) + ':' + pad(Math.floor(s / 60) % 60) + ':' + pad(s % 60)
    }

    /** What the row is about: asset, name or coordinates. */
    const target = r => {
        if (r.asset) return asset(r.asset)
        if (r.name) return r.name
        if (r.text) return r.text
        if (r.type === 'scroll' && r.deltaY !== undefined) return r.deltaY > 0 ? '往下' : '往上'
        const p = r.target || r.poi || (r.x !== undefined ? r : null)
        return p ? '座標 ' + xy(p) : ''
    }

    /** Result column: text plus st-* class. */
    const status = r => {
        if (CHECKS.includes(r.type) && r.source === 'kcauto') {
            if (r.pending) return { text: '進行中', cls: 'wait' }
            if (r.result === true) return { text: '✓ ' + (r.ms !== undefined ? secs(r.ms) : '找到'), cls: 'ok' }
            if (r.result === false) return { text: '✗ ' + (r.ms !== undefined ? secs(r.ms) : '沒找到'), cls: 'bad' }
            return { text: '—', cls: 'muted' }
        }
        if (r.poi) {
            if (!r.poi.done) return { text: '執行中', cls: 'run' }
            if (r.poi.error) return { text: '✗ 失敗', cls: 'bad' }
            return { text: '完成 ' + secs(r.poi.ms || 0), cls: 'ok' }
        }
        if (r.source === 'viewer') return { text: '網頁送出', cls: 'muted' }
        if (r.type === 'note') return { text: '', cls: 'muted' }
        return { text: '已送出', cls: 'muted' }
    }

    /** One-line sentence for the "now" bar. */
    const sentence = r => {
        if (!r) return ''
        const t = target(r)
        if (r.type === 'note') return t
        if (r.source === 'kcauto' && CHECKS.includes(r.type)) {
            if (r.pending) return verb(r.type) + '「' + t + '」…'
            if (r.result === true) return '找到「' + t + '」'
            if (r.result === false) return '沒找到「' + t + '」'
        }
        return verb(r.type) + (t ? ' ' + t : '')
    }

    const isFail = r => r.result === false || !!(r.poi && r.poi.error)
    const isHover = r => r.type === 'hover'
    const kind = r => (CHECKS.includes(r.type) && r.source === 'kcauto' ? 'check' : POINTER.includes(r.type) || r.source === 'viewer' ? 'pointer' : 'other')

    /**
     * Turns raw feed events into rows: a check's end updates its start row, and
     * the poi command right after a kcauto click/drag joins that kcauto row.
     */
    class Feed {
        constructor() {
            this.listeners = { reset: [], insert: [], update: [], module: [] }
            this.reset()
        }
        on(name, fn) { this.listeners[name].push(fn) }
        fire(name, ...args) { for (const fn of this.listeners[name]) fn(...args) }
        reset() {
            this.rows = []
            this.module = null
            this.current = null
            this.lastKcauto = 0
            this.pendingChecks = new Map()
            this.bySeq = new Map()
            this.awaitPoi = null
            this.nextId = 1
        }

        hello(data) {
            this.reset()
            this.module = data.module || null
            this.lastKcauto = data.kcautoSeenAt || 0
            for (const e of data.backlog || []) this.add(e, true)
            if (data.module) this.module = data.module
            this.fire('reset')
            this.fire('module')
        }

        insert(r, quiet) {
            r.id = this.nextId++
            r.mod = this.module ? this.module.name : null
            this.rows.push(r)
            if (this.rows.length > MAX_ROWS) this.rows.shift()
            if (!quiet) this.fire('insert', r)
            return r
        }
        update(r, quiet) { if (!quiet) this.fire('update', r); return r }

        add(e, quiet) {
            if (!e || e.type === 'capture') return null
            if (e.source === 'kcauto') {
                this.lastKcauto = e.at
                if (e.type === 'module') {
                    this.module = { name: e.name, text: e.text, at: e.at }
                    if (!quiet) this.fire('module')
                    return null
                }
                const key = e.type + '|' + (e.asset || e.name || '')
                if (CHECKS.includes(e.type) && e.phase === 'end' && this.pendingChecks.has(key)) {
                    const r = this.pendingChecks.get(key)
                    this.pendingChecks.delete(key)
                    Object.assign(r, { pending: false, result: e.result, ms: e.ms, match: e.match, cached: e.cached })
                    this.current = r
                    return this.update(r, quiet)
                }
                const r = { ...e }
                if (CHECKS.includes(e.type)) {
                    r.pending = e.result === undefined
                    // an older start for the same asset never got its end
                    const old = this.pendingChecks.get(key)
                    if (old) { old.pending = false; this.update(old, quiet) }
                    if (r.pending) this.pendingChecks.set(key, r)
                    else this.pendingChecks.delete(key)
                }
                if (POINTER.includes(e.type)) this.awaitPoi = r
                this.current = r
                return this.insert(r, quiet)
            }
            if (e.source === 'poi') {
                if (e.phase === 'end') {
                    const r = this.bySeq.get(e.ref)
                    if (!r) return null
                    this.bySeq.delete(e.ref)
                    Object.assign(r.poi, { done: true, ms: e.ms, error: e.error })
                    return this.update(r, quiet)
                }
                const p = { x: e.x, y: e.y, end: e.end, deltaY: e.deltaY }
                const k = this.awaitPoi
                if (k && k.type === e.type && !k.poi && e.at - k.at < PAIR_MS) {
                    this.awaitPoi = null
                    k.poi = p
                    this.bySeq.set(e.seq, k)
                    return this.update(k, quiet)
                }
                const r = { ...e, poi: p }
                this.bySeq.set(e.seq, r)
                if (this.bySeq.size > 50) this.bySeq.delete(this.bySeq.keys().next().value)
                return this.insert(r, quiet)
            }
            if (e.source === 'viewer' && (e.type === 'down' || e.type === 'wheel' || e.type === 'click')) {
                return this.insert({ ...e }, quiet)
            }
            return null
        }
    }

    /** WebSocket feed with reconnect; onState(true|false). */
    const connect = (feed, onState, onRaw) => {
        const open = () => {
            const ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host +
                '/ws?token=' + encodeURIComponent(token))
            ws.onopen = () => onState(true)
            ws.onmessage = msg => {
                let data
                try { data = JSON.parse(msg.data) } catch (_) { return }
                if (data.type === 'hello') feed.hello(data)
                else if (data.type === 'activity') {
                    feed.add(data.event, false)
                    if (onRaw) onRaw(data.event)
                }
            }
            ws.onclose = () => { onState(false); setTimeout(open, 2000) }
        }
        open()
    }

    const el = (tag, cls, text) => {
        const n = document.createElement(tag)
        if (cls) n.className = cls
        if (text !== undefined) n.textContent = text
        return n
    }

    const store = {
        get: (k, d) => { try { const v = localStorage.getItem('rv.' + k); return v === null ? d : JSON.parse(v) } catch (_) { return d } },
        set: (k, v) => { try { localStorage.setItem('rv.' + k, JSON.stringify(v)) } catch (_) {} }
    }

    window.RV = {
        token, Feed, connect, el, store, moduleName, verb, time, timeMs, asset, xy, box, secs, duration,
        target, status, sentence, isFail, isHover, kind, CHECKS, SOURCES
    }
}

module.exports = { commonCss, clientCommon }

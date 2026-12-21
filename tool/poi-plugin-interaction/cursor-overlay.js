/**
 * Virtual cursor overlay (kcauto fork).
 *
 * Shows where the plugin's synthetic pointer is. It is drawn in poi's own
 * window (the host renderer DOM), stacked above the game <webview> element,
 * and never injected into the game page. webContents.capturePage() /
 * <webview>.capturePage() only capture the guest page, so the overlay can
 * never appear in kcauto's (38591) or remote-view's (38600) screenshots.
 *
 * The overlay has pointer-events: none so it never intercepts the user's
 * own mouse. When disabled, no DOM is created at all.
 */

const GAME_WIDTH = 1200

const ROOT_ID = 'kcauto-cursor-overlay'
const STYLE_ID = 'kcauto-cursor-overlay-style'
const CONFIG_KEY = 'plugin.interaction.cursorOverlay'
const ENV_KEY = 'KCAUTO_CURSOR_OVERLAY'
const IDLE_MS = 3000
const RIPPLE_MS = 450

const CSS = `
#${ROOT_ID} {
    position: fixed;
    pointer-events: none;
    overflow: hidden;
    z-index: 2147483000;
    margin: 0;
    padding: 0;
    border: 0;
}
#${ROOT_ID} * { pointer-events: none; }
#${ROOT_ID} .kco-cursor {
    position: absolute;
    left: 0;
    top: 0;
    width: 22px;
    height: 22px;
    margin: -2px 0 0 -2px;
    transition: opacity 400ms ease;
    opacity: 1;
    will-change: transform;
}
#${ROOT_ID} .kco-cursor.kco-idle { opacity: 0; }
#${ROOT_ID} .kco-cursor svg { display: block; width: 100%; height: 100%; }
#${ROOT_ID} .kco-cursor path {
    fill: rgba(255, 64, 129, 0.9);
    stroke: #fff;
    stroke-width: 1.5;
}
#${ROOT_ID} .kco-cursor.kco-pressed path { fill: rgba(255, 171, 0, 0.95); }
#${ROOT_ID} .kco-cursor.kco-pressed { width: 26px; height: 26px; }
#${ROOT_ID} .kco-ripple {
    position: absolute;
    left: 0;
    top: 0;
    width: 36px;
    height: 36px;
    margin: -18px 0 0 -18px;
    border-radius: 50%;
    border: 3px solid rgba(255, 64, 129, 0.85);
    box-sizing: border-box;
    animation: kco-ripple ${RIPPLE_MS}ms ease-out forwards;
}
@keyframes kco-ripple {
    from { transform: var(--kco-pos) scale(0.3); opacity: 1; }
    to { transform: var(--kco-pos) scale(1.6); opacity: 0; }
}
`

const CURSOR_SVG =
    '<svg viewBox="0 0 22 22" xmlns="http://www.w3.org/2000/svg">' +
    '<path d="M2 2 L2 18 L6.5 13.8 L9.6 20.5 L12.6 19.1 L9.6 12.6 L15.6 12.6 Z"/>' +
    '</svg>'

const FALSY = ['0', 'false', 'off', 'no']

/**
 * Whether the overlay should run. The environment variable can force it
 * off (KCAUTO_CURSOR_OVERLAY=0/false/off/no) or on; otherwise poi's config
 * `plugin.interaction.cursorOverlay` decides (default: on).
 */
function isOverlayEnabled(config, env = (typeof process !== 'undefined' ? process.env : {})) {
    const raw = env && env[ENV_KEY]

    if (raw !== undefined && raw !== '') {
        return !FALSY.includes(String(raw).trim().toLowerCase())
    }

    if (config && typeof config.get === 'function') {
        return config.get(CONFIG_KEY, true) !== false
    }

    return true
}

/**
 * Map a synthetic event position (webview pixels, i.e. game coordinates
 * multiplied by `scale` as in InteractionServer._scalePoint) to a position
 * inside the overlay, which covers the webview element's bounding rect.
 */
function toOverlayPoint(rect, px, py, scale) {
    const gameX = px / scale
    const gameY = py / scale
    const cssPerGame = rect.width / GAME_WIDTH

    return { x: gameX * cssPerGame, y: gameY * cssPerGame }
}

/**
 * Find the game <webview> element in poi's window.
 */
function findWebviewElement(win) {
    let ref = null

    try {
        ref = win.getStore ? win.getStore('layout.webview.ref') : null
    } catch (error) {
        ref = null
    }

    const candidates = [ref && ref.view, ref && ref.webview, ref && ref.element, ref]

    for (const candidate of candidates) {
        if (candidate && typeof candidate.getBoundingClientRect === 'function') {
            return candidate
        }
    }

    const doc = win.document

    return (doc && typeof doc.querySelector === 'function' && doc.querySelector('webview')) || null
}

class CursorOverlay {
    /**
     * options:
     *   win      - poi's renderer window (window)
     *   getScale - () => webview pixels per game pixel
     *   timers   - { setTimeout, clearTimeout } (tests)
     *   idleMs   - fade-out delay (default 3000)
     */
    constructor(options) {
        this.win = options.win
        this.getScale = options.getScale
        this.timers = options.timers || {
            setTimeout: (fn, ms) => setTimeout(fn, ms),
            clearTimeout: id => clearTimeout(id)
        }
        this.idleMs = options.idleMs || IDLE_MS

        this.element = null
        this.root = null
        this.cursor = null
        this.last = null
        this.pressed = false
        this.idleTimer = null
        this.listeners = []
        this.resizeObserver = null
    }

    /**
     * Mirror one input event that was just sent to the game. Never throws:
     * the overlay must not break real input.
     */
    handle(event) {
        try {
            this._handle(event)
        } catch (error) {
            if (typeof console !== 'undefined') {
                console.warn(`[kcauto cursor overlay] ${error.message}`)
            }
        }
    }

    _handle(event) {
        if (!event || !Number.isFinite(event.x) || !Number.isFinite(event.y)) return
        if (!this._ensureMounted()) return

        this.last = { x: event.x, y: event.y }

        if (event.type === 'mouseDown') {
            this.pressed = true
        } else if (event.type === 'mouseUp') {
            this.pressed = false
        } else if (event.type === 'mouseMove') {
            // Drag moves carry the held button.
            this.pressed = Boolean(event.button)
        }

        this._place()
        this._setClass(this.cursor, 'kco-pressed', this.pressed)
        this._setClass(this.cursor, 'kco-idle', false)

        if (event.type === 'mouseDown') this._ripple()

        if (this.idleTimer !== null) this.timers.clearTimeout(this.idleTimer)
        this.idleTimer = this.timers.setTimeout(() => {
            this.idleTimer = null
            if (this.cursor) this._setClass(this.cursor, 'kco-idle', true)
        }, this.idleMs)
    }

    /**
     * Remove every DOM node and listener the overlay created.
     */
    destroy() {
        if (this.idleTimer !== null) {
            this.timers.clearTimeout(this.idleTimer)
            this.idleTimer = null
        }

        for (const [target, type, fn, capture] of this.listeners) {
            target.removeEventListener(type, fn, capture)
        }

        this.listeners = []

        if (this.resizeObserver) {
            this.resizeObserver.disconnect()
            this.resizeObserver = null
        }

        if (this.root && this.root.parentNode) this.root.parentNode.removeChild(this.root)

        const doc = this.element && this.element.ownerDocument
        const style = doc && doc.getElementById && doc.getElementById(STYLE_ID)

        if (style && style.parentNode) style.parentNode.removeChild(style)

        this.element = null
        this.root = null
        this.cursor = null
    }

    _ensureMounted() {
        const element = findWebviewElement(this.win)

        if (!element) return false

        if (element === this.element && this.root && this.root.parentNode) return true

        // The webview was (re)created, e.g. poi layout change: remount.
        this.destroy()

        const doc = element.ownerDocument || this.win.document

        if (!doc || !doc.body) return false

        if (!doc.getElementById(STYLE_ID)) {
            const style = doc.createElement('style')
            style.id = STYLE_ID
            style.textContent = CSS;
            (doc.head || doc.body).appendChild(style)
        }

        const root = doc.createElement('div')
        root.id = ROOT_ID
        root.setAttribute('aria-hidden', 'true')
        root.style.pointerEvents = 'none'

        const cursor = doc.createElement('div')
        cursor.className = 'kco-cursor'
        cursor.innerHTML = CURSOR_SVG
        root.appendChild(cursor)

        // Host document body: outside the webview's guest page.
        doc.body.appendChild(root)

        this.element = element
        this.root = root
        this.cursor = cursor

        const view = doc.defaultView || this.win
        const realign = () => this._place()

        if (view && typeof view.addEventListener === 'function') {
            view.addEventListener('resize', realign, false)
            view.addEventListener('scroll', realign, true)
            this.listeners.push([view, 'resize', realign, false], [view, 'scroll', realign, true])
        }

        if (view && typeof view.ResizeObserver === 'function') {
            this.resizeObserver = new view.ResizeObserver(realign)
            this.resizeObserver.observe(element)
        }

        return true
    }

    /**
     * Align the overlay with the webview and put the cursor at the last
     * event position. Also called on window resize / scroll.
     */
    _place() {
        if (!this.root || !this.element) return

        const rect = this.element.getBoundingClientRect()
        const style = this.root.style

        style.left = `${rect.left}px`
        style.top = `${rect.top}px`
        style.width = `${rect.width}px`
        style.height = `${rect.height}px`

        if (!this.last) return

        const point = toOverlayPoint(rect, this.last.x, this.last.y, this.getScale())

        this.position = point
        this.cursor.style.transform = `translate(${point.x}px, ${point.y}px)`
    }

    _ripple() {
        if (!this.position) return

        const doc = this.root.ownerDocument
        const ring = doc.createElement('div')
        const pos = `translate(${this.position.x}px, ${this.position.y}px)`

        ring.className = 'kco-ripple'
        ring.style.setProperty('--kco-pos', pos)
        ring.style.transform = pos
        this.root.insertBefore(ring, this.cursor)

        this.timers.setTimeout(() => {
            if (ring.parentNode) ring.parentNode.removeChild(ring)
        }, RIPPLE_MS + 50)
    }

    _setClass(node, name, on) {
        if (on) node.classList.add(name)
        else node.classList.remove(name)
    }
}

module.exports = {
    CursorOverlay,
    isOverlayEnabled,
    toOverlayPoint,
    findWebviewElement,
    ROOT_ID,
    STYLE_ID,
    CONFIG_KEY,
    ENV_KEY,
    IDLE_MS
}

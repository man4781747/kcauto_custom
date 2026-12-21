// Offline tests for the virtual cursor overlay (kcauto fork).
// Run: node --test test/*.test.js   (no poi / Electron; never touches 38591)
const test = require('node:test')
const assert = require('node:assert/strict')
const Module = require('node:module')

const {
    CursorOverlay,
    isOverlayEnabled,
    toOverlayPoint,
    ROOT_ID,
    STYLE_ID,
    CONFIG_KEY,
    ENV_KEY
} = require('../cursor-overlay')

// ---- minimal fake DOM ----------------------------------------------------

class FakeNode {
    constructor(doc, tagName) {
        this.ownerDocument = doc
        this.tagName = tagName.toUpperCase()
        this.children = []
        this.parentNode = null
        this.attributes = {}
        this.id = ''
        this.innerHTML = ''
        this.textContent = ''
        const props = {}
        this.style = {
            setProperty: (key, value) => { props[key] = value },
            getPropertyValue: key => props[key]
        }
        const classes = new Set()
        this.classList = {
            add: name => classes.add(name),
            remove: name => classes.delete(name),
            contains: name => classes.has(name)
        }
        Object.defineProperty(this, 'className', {
            get: () => [...classes].join(' '),
            set: value => {
                classes.clear()
                String(value).split(/\s+/).filter(Boolean).forEach(c => classes.add(c))
            }
        })
    }

    setAttribute(key, value) { this.attributes[key] = value }

    appendChild(child) {
        if (child.parentNode) child.parentNode.removeChild(child)
        child.parentNode = this
        this.children.push(child)
        return child
    }

    insertBefore(child, ref) {
        if (child.parentNode) child.parentNode.removeChild(child)
        child.parentNode = this
        const i = this.children.indexOf(ref)
        this.children.splice(i < 0 ? this.children.length : i, 0, child)
        return child
    }

    removeChild(child) {
        this.children = this.children.filter(c => c !== child)
        child.parentNode = null
        return child
    }

    contains(node) {
        for (let n = node; n; n = n.parentNode) if (n === this) return true
        return false
    }

    * walk() {
        yield this
        for (const c of this.children) yield* c.walk()
    }
}

function fakeDocument() {
    const listeners = []
    const doc = {
        created: 0,
        listeners,
        defaultView: {
            addEventListener: (type, fn, capture) => listeners.push({ type, fn, capture }),
            removeEventListener: (type, fn) => {
                const i = listeners.findIndex(l => l.type === type && l.fn === fn)
                if (i >= 0) listeners.splice(i, 1)
            }
        },
        createElement: tag => {
            doc.created += 1
            return new FakeNode(doc, tag)
        },
        getElementById: id => {
            for (const root of [doc.head, doc.body]) {
                for (const n of root.walk()) if (n.id === id) return n
            }
            return null
        },
        querySelector: sel => {
            for (const n of doc.body.walk()) if (n.tagName === sel.toUpperCase()) return n
            return null
        },
        fire: type => listeners.filter(l => l.type === type).forEach(l => l.fn())
    }
    doc.head = new FakeNode(doc, 'head')
    doc.body = new FakeNode(doc, 'body')
    return doc
}

// The guest page's webContents: the overlay must never touch it.
function guestWebContents(events) {
    const forbidden = name => () => { throw new Error(`overlay touched guest: ${name}`) }

    return {
        sendInputEvent: e => events.push(e),
        executeJavaScript: forbidden('executeJavaScript'),
        insertCSS: forbidden('insertCSS'),
        send: forbidden('send'),
        reload: () => {},
        capturePage: async rect => fakeImage(rect)
    }
}

function fakeImage(rect) {
    return {
        rect,
        isEmpty: () => false,
        getSize: () => ({ width: rect.width, height: rect.height }),
        getBitmap: () => Buffer.alloc(rect.width * rect.height * 4, 7)
    }
}

/**
 * poi-like window: a <webview> in the host body whose bounding rect we
 * control, plus `layout.webview` dimensions used by _scalePoint.
 */
function fakePoi({ width = 1200, rect = { left: 0, top: 0, width: 1200, height: 720 }, config = {} } = {}) {
    const doc = fakeDocument()
    const webview = new FakeNode(doc, 'webview')
    const events = []
    const webContents = guestWebContents(events)
    const captures = []

    webview.rect = Object.assign({}, rect)
    webview.getBoundingClientRect = () => Object.assign({}, webview.rect)
    webview.getWebContents = () => webContents
    webview.capturePage = async r => {
        captures.push(r)
        return fakeImage(r)
    }
    doc.body.appendChild(webview)
    doc.created = 0

    const win = {
        document: doc,
        getStore: (key, fallback) => {
            if (key === 'layout.webview') return { width, height: width * 0.6 }
            if (key === 'layout.webview.ref') return webview
            if (key === 'config.poi.appearance.zoom') return 1
            return fallback
        },
        config: {
            values: Object.assign({}, config),
            get(key, fallback) { return key in this.values ? this.values[key] : fallback },
            set(key, value) { this.values[key] = value }
        }
    }

    return { win, doc, webview, events, captures }
}

function fakeTimers() {
    let now = 0
    let nextId = 1
    const pending = new Map()

    return {
        setTimeout: (fn, ms) => {
            const id = nextId++
            pending.set(id, { fn, at: now + ms })
            return id
        },
        clearTimeout: id => pending.delete(id),
        advance(ms) {
            now += ms
            for (const [id, t] of [...pending]) {
                if (t.at <= now) {
                    pending.delete(id)
                    t.fn()
                }
            }
        }
    }
}

const overlayRoot = doc => doc.getElementById(ROOT_ID)
const cursorOf = doc => overlayRoot(doc).children.find(c => c.classList.contains('kco-cursor'))

// ---- tests ---------------------------------------------------------------

test('toOverlayPoint converts webview pixels back through the game scale', () => {
    // 1800 px webview (scale 1.5), shown at 1800 css px.
    assert.deepEqual(toOverlayPoint({ width: 1800 }, 900, 450, 1.5), { x: 900, y: 450 })
    // Same input, but the element is drawn at 900 css px (e.g. poi zoom 0.5).
    assert.deepEqual(toOverlayPoint({ width: 900 }, 900, 450, 1.5), { x: 450, y: 225 })
    // Game (600, 300) at scale 1 into a 1200 wide element.
    assert.deepEqual(toOverlayPoint({ width: 1200 }, 600, 300, 1), { x: 600, y: 300 })
})

test('isOverlayEnabled: default on, config switch, env override', () => {
    const config = values => ({ get: (k, f) => (k in values ? values[k] : f) })

    assert.equal(isOverlayEnabled(config({}), {}), true)
    assert.equal(isOverlayEnabled(config({ [CONFIG_KEY]: false }), {}), false)
    assert.equal(isOverlayEnabled(config({ [CONFIG_KEY]: true }), {}), true)

    for (const off of ['0', 'false', 'OFF', 'no']) {
        assert.equal(isOverlayEnabled(config({ [CONFIG_KEY]: true }), { [ENV_KEY]: off }), false)
    }

    assert.equal(isOverlayEnabled(config({ [CONFIG_KEY]: false }), { [ENV_KEY]: '1' }), true)
    assert.equal(isOverlayEnabled(config({ [CONFIG_KEY]: false }), { [ENV_KEY]: '' }), false)
    assert.equal(isOverlayEnabled(undefined, {}), true)
})

test('overlay sits over the webview rect, in the host body, click-through', () => {
    const { win, doc, webview } = fakePoi({ width: 1800, rect: { left: 50, top: 30, width: 1800, height: 1080 } })
    const overlay = new CursorOverlay({ win, getScale: () => 1.5, timers: fakeTimers() })

    overlay.handle({ type: 'mouseMove', x: 900, y: 450 })

    const root = overlayRoot(doc)
    assert.ok(root)
    assert.equal(root.parentNode, doc.body)
    assert.equal(webview.contains(root), false)
    assert.equal(root.style.pointerEvents, 'none')
    assert.equal(root.style.left, '50px')
    assert.equal(root.style.top, '30px')
    assert.equal(root.style.width, '1800px')
    assert.equal(root.style.height, '1080px')
    assert.equal(cursorOf(doc).style.transform, 'translate(900px, 450px)')

    const css = doc.getElementById(STYLE_ID).textContent
    assert.match(css, /pointer-events: none/)
    assert.match(css, /position: fixed/)
})

test('overlay follows window resize and scroll', () => {
    const { win, doc, webview } = fakePoi()
    const overlay = new CursorOverlay({ win, getScale: () => 1, timers: fakeTimers() })

    overlay.handle({ type: 'mouseMove', x: 600, y: 360 })

    // Window shrinks: the webview is now drawn at 600x360 from (10, 20).
    webview.rect = { left: 10, top: 20, width: 600, height: 360 }
    doc.fire('resize')

    const root = overlayRoot(doc)
    assert.equal(root.style.left, '10px')
    assert.equal(root.style.width, '600px')
    assert.equal(cursorOf(doc).style.transform, 'translate(300px, 180px)')

    // Page scrolled: only the rect origin moves.
    webview.rect = { left: 10, top: -80, width: 600, height: 360 }
    doc.fire('scroll')
    assert.equal(root.style.top, '-80px')
    assert.equal(cursorOf(doc).style.transform, 'translate(300px, 180px)')
})

test('click ripple, pressed/drag style, and release', () => {
    const { win, doc } = fakePoi()
    const timers = fakeTimers()
    const overlay = new CursorOverlay({ win, getScale: () => 1, timers })

    overlay.handle({ type: 'mouseMove', x: 100, y: 100 })
    overlay.handle({ type: 'mouseDown', x: 100, y: 100, button: 'left' })

    const ripples = () => overlayRoot(doc).children.filter(c => c.classList.contains('kco-ripple'))
    assert.equal(ripples().length, 1)
    assert.equal(ripples()[0].style.transform, 'translate(100px, 100px)')
    assert.ok(cursorOf(doc).classList.contains('kco-pressed'))

    overlay.handle({ type: 'mouseMove', x: 150, y: 120, button: 'left' })
    assert.ok(cursorOf(doc).classList.contains('kco-pressed'), 'drag keeps pressed style')

    overlay.handle({ type: 'mouseUp', x: 150, y: 120, button: 'left' })
    assert.equal(cursorOf(doc).classList.contains('kco-pressed'), false)

    timers.advance(600)
    assert.equal(ripples().length, 0, 'ripple removed after its animation')
})

test('cursor fades out after 3 s idle and comes back on the next event', () => {
    const { win, doc } = fakePoi()
    const timers = fakeTimers()
    const overlay = new CursorOverlay({ win, getScale: () => 1, timers })

    overlay.handle({ type: 'mouseMove', x: 10, y: 10 })
    timers.advance(2900)
    assert.equal(cursorOf(doc).classList.contains('kco-idle'), false)

    overlay.handle({ type: 'mouseMove', x: 20, y: 20 })
    timers.advance(2900)
    assert.equal(cursorOf(doc).classList.contains('kco-idle'), false, 'timer restarts on activity')

    timers.advance(200)
    assert.ok(cursorOf(doc).classList.contains('kco-idle'))

    overlay.handle({ type: 'mouseMove', x: 30, y: 30 })
    assert.equal(cursorOf(doc).classList.contains('kco-idle'), false)
})

test('destroy removes all DOM and listeners', () => {
    const { win, doc } = fakePoi()
    const overlay = new CursorOverlay({ win, getScale: () => 1, timers: fakeTimers() })

    overlay.handle({ type: 'mouseMove', x: 10, y: 10 })
    assert.ok(doc.listeners.length > 0)

    overlay.destroy()
    assert.equal(overlayRoot(doc), null)
    assert.equal(doc.getElementById(STYLE_ID), null)
    assert.equal(doc.listeners.length, 0)
})

test('no webview yet: no DOM, no error', () => {
    const { win, doc, webview } = fakePoi()
    doc.body.removeChild(webview)
    win.getStore = () => null

    const overlay = new CursorOverlay({ win, getScale: () => 1, timers: fakeTimers() })
    overlay.handle({ type: 'mouseMove', x: 10, y: 10 })

    assert.equal(doc.created, 0)
})

// ---- server integration (through the real index.js) ----------------------

/**
 * Load index.js with a stub React and a fake poi window. The interaction
 * port is forced to 0 (ephemeral) so this can never bind 38591.
 */
async function loadPlugin(poi) {
    const originalLoad = Module._load
    const reactStub = { createElement: () => null, Component: class {} }

    global.window = poi.win
    poi.win.config.values['plugin.interaction.port'] = 0

    for (const key of Object.keys(require.cache)) {
        if (key.includes('poi-plugin-interaction') && !key.includes(`${require('node:path').sep}test${require('node:path').sep}`)) {
            delete require.cache[key]
        }
    }

    Module._load = function (request, ...rest) {
        if (request === 'react') return reactStub
        return originalLoad.call(this, request, ...rest)
    }

    try {
        const plugin = require('../index')
        const server = poi.win.__kancolleInteractionServer
        assert.ok(server)
        server._sleep = () => Promise.resolve()
        // Let listen() finish so pluginWillUnload can really close it.
        if (!server.server.listening) {
            await new Promise(resolve => server.server.once('listening', resolve))
        }
        assert.notEqual(server.server.address().port, 38591)
        return { plugin, server }
    } finally {
        Module._load = originalLoad
    }
}

test('disabled in config: clicks work and no overlay DOM is ever created', async () => {
    const saved = process.env[ENV_KEY]
    delete process.env[ENV_KEY]

    try {
        const poi = fakePoi({ config: { [CONFIG_KEY]: false } })
        const { plugin, server } = await loadPlugin(poi)

        assert.equal(server.overlay, null)
        await server._click(600, 360)
        await server._drag(100, 100, 500, 500)

        assert.ok(poi.events.some(e => e.type === 'mouseDown'))
        assert.equal(poi.doc.created, 0)
        assert.equal(overlayRoot(poi.doc), null)

        plugin.pluginWillUnload()
    } finally {
        if (saved !== undefined) process.env[ENV_KEY] = saved
    }
})

test('disabled by env var overrides config', async () => {
    const saved = process.env[ENV_KEY]
    process.env[ENV_KEY] = '0'

    try {
        const poi = fakePoi({ config: { [CONFIG_KEY]: true } })
        const { plugin, server } = await loadPlugin(poi)

        await server._click(600, 360)
        assert.equal(poi.doc.created, 0)
        plugin.pluginWillUnload()
    } finally {
        if (saved === undefined) delete process.env[ENV_KEY]
        else process.env[ENV_KEY] = saved
    }
})

test('enabled (default): overlay tracks every event of a click', async () => {
    const saved = process.env[ENV_KEY]
    delete process.env[ENV_KEY]

    try {
        const poi = fakePoi({ width: 1800, rect: { left: 0, top: 40, width: 1800, height: 1080 } })
        const { plugin, server } = await loadPlugin(poi)

        assert.ok(server.overlay)

        const seen = []
        const handle = server.overlay.handle.bind(server.overlay)
        server.overlay.handle = event => {
            seen.push(event)
            handle(event)
        }

        await server._click(400, 200)

        assert.equal(seen.length, poi.events.length, 'one overlay update per input event')
        assert.deepEqual(seen.map(e => e.type), poi.events.map(e => e.type))
        // Game (400, 200) -> webview px (600, 300) at scale 1.5 -> css (600, 300).
        assert.equal(cursorOf(poi.doc).style.transform, 'translate(600px, 300px)')
        assert.equal(overlayRoot(poi.doc).style.top, '40px')

        plugin.pluginWillUnload()
        assert.equal(overlayRoot(poi.doc), null, 'unload removes the overlay')
    } finally {
        if (saved !== undefined) process.env[ENV_KEY] = saved
    }
})

test('capture is unaffected: guest-only capture, overlay outside the webview', async () => {
    const saved = process.env[ENV_KEY]
    delete process.env[ENV_KEY]

    try {
        const poi = fakePoi()
        const { plugin, server } = await loadPlugin(poi)

        await server._click(600, 360)
        assert.ok(overlayRoot(poi.doc), 'overlay is showing')

        const written = []
        await server._capture({ write: buf => written.push(buf) }, 5)

        // Capture still asks the webview (guest page) for exactly the game rect.
        assert.deepEqual(poi.captures, [{ x: 0, y: 0, width: 1200, height: 720 }])
        assert.equal(written.length, 1)

        // Frame payload is the guest bitmap, untouched.
        const frame = written[0]
        const bitmap = frame.subarray(4 + 1 + 13)
        assert.equal(bitmap.length, 1200 * 720 * 4)
        assert.ok(bitmap.every(b => b === 7))

        // Overlay lives in the host body, not under the webview, and the
        // guest webContents was never scripted (its spies would throw).
        assert.equal(poi.webview.contains(overlayRoot(poi.doc)), false)
        assert.equal(poi.webview.children.length, 0)

        plugin.pluginWillUnload()
    } finally {
        if (saved !== undefined) process.env[ENV_KEY] = saved
    }
})

test('a broken overlay never breaks input', async () => {
    const saved = process.env[ENV_KEY]
    delete process.env[ENV_KEY]
    const warn = console.warn
    console.warn = () => {}

    try {
        const poi = fakePoi()
        const { plugin, server } = await loadPlugin(poi)

        poi.webview.getBoundingClientRect = () => { throw new Error('boom') }
        await server._click(600, 360)

        assert.ok(poi.events.some(e => e.type === 'mouseUp'))
        plugin.pluginWillUnload()
    } finally {
        console.warn = warn
        if (saved !== undefined) process.env[ENV_KEY] = saved
    }
})

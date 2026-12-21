// Offline tests for the kcauto fork's pointer trajectories.
// Run: node --test test/   (no poi / Electron needed; never touches 38591)
const test = require('node:test')
const assert = require('node:assert/strict')
const net = require('node:net')

const {
    MIN_STEPS,
    MAX_STEPS,
    MOVE_MIN_MS,
    MOVE_MAX_MS,
    ease,
    buildPath,
    entryPoint
} = require('../mouse-path')
const { JSON_PACKET, PacketDecoder, encodeJson } = require('../protocol')

// Deterministic PRNG (mulberry32) so failures are reproducible.
function seeded(seed) {
    let a = seed >>> 0

    return () => {
        a = (a + 0x6D2B79F5) >>> 0
        let t = a
        t = Math.imul(t ^ (t >>> 15), t | 1)
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61)

        return ((t ^ (t >>> 14)) >>> 0) / 4294967296
    }
}

const BOUNDS = { width: 1200, height: 720 }
const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y)

function randomPoint(random) {
    return {
        x: Math.floor(random() * BOUNDS.width),
        y: Math.floor(random() * BOUNDS.height)
    }
}

test('ease is monotonic from 0 to 1', () => {
    assert.equal(ease(0), 0)
    assert.equal(ease(1), 1)

    let prev = 0

    for (let i = 1; i <= 100; i += 1) {
        const v = ease(i / 100)
        assert.ok(v >= prev)
        prev = v
    }
})

test('paths end exactly on target, stay continuous and in range', () => {
    const random = seeded(1)

    for (let run = 0; run < 3000; run += 1) {
        const from = randomPoint(random)
        const to = randomPoint(random)
        const d = dist(from, to)
        const path = buildPath(from, to, { random, bounds: BOUNDS })
        const last = path[path.length - 1]

        assert.deepEqual({ x: last.x, y: last.y }, to)

        if (d < 2) {
            assert.equal(path.length, 1)
            continue
        }

        assert.ok(path.length >= MIN_STEPS && path.length <= MAX_STEPS,
            `steps ${path.length} for distance ${d}`)

        const total = path.reduce((sum, p) => sum + p.delay, 0)
        assert.ok(total >= MOVE_MIN_MS && total <= MOVE_MAX_MS, `duration ${total}`)

        let prev = from
        let longest = 0

        for (const p of path) {
            assert.ok(Number.isInteger(p.x) && Number.isInteger(p.y))
            assert.ok(p.x >= 0 && p.x < BOUNDS.width && p.y >= 0 && p.y < BOUNDS.height)
            assert.ok(p.delay >= 0)
            longest = Math.max(longest, dist(prev, p))
            prev = p
        }

        // Continuity: no single step covers more than ~30% of the distance
        // (a jump straight to the target would be 100%).
        assert.ok(longest <= Math.max(4, d * 0.3), `step ${longest} of ${d}`)
    }
})

test('long paths are curved, not straight lines', () => {
    const random = seeded(2)
    let curved = 0

    for (let run = 0; run < 500; run += 1) {
        const from = { x: 100, y: 600 }
        const to = { x: 1100, y: 100 }
        const path = buildPath(from, to, { random })
        const d = dist(from, to)
        // Largest perpendicular deviation from the straight segment.
        const deviation = Math.max(...path.map(p =>
            Math.abs(((to.x - from.x) * (from.y - p.y)) - ((from.x - p.x) * (to.y - from.y))) / d))

        if (deviation >= d * 0.03) curved += 1
    }

    assert.equal(curved, 500)
})

test('speed accelerates then decelerates', () => {
    const random = seeded(3)

    for (let run = 0; run < 500; run += 1) {
        const from = { x: 50, y: 50 }
        const to = { x: 1000, y: 650 }
        const path = buildPath(from, to, { random })
        const steps = [from, ...path].slice(1).map((p, i) => dist([from, ...path][i], p))
        const mid = Math.max(...steps.slice(2, -2))

        assert.ok(steps[0] < mid && steps[steps.length - 1] < mid)
    }
})

test('step count grows with distance (8 short, 25 long)', () => {
    const random = seeded(4)
    const short = buildPath({ x: 500, y: 300 }, { x: 520, y: 300 }, { random })
    const long = buildPath({ x: 0, y: 0 }, { x: 1199, y: 719 }, { random })

    assert.ok(short.length <= 10, `short ${short.length}`)
    assert.equal(long.length, MAX_STEPS)
})

test('custom duration range (drag) is respected', () => {
    const random = seeded(5)

    for (let run = 0; run < 500; run += 1) {
        const path = buildPath(randomPoint(random), { x: 600, y: 360 },
            { random, minMs: 200, maxMs: 450 })

        if (path.length === 1) continue

        const total = path.reduce((sum, p) => sum + p.delay, 0)
        assert.ok(total >= 200 && total <= 450, `duration ${total}`)
    }
})

test('entry point is near the target and inside the view', () => {
    const random = seeded(6)

    for (let run = 0; run < 1000; run += 1) {
        const to = randomPoint(random)
        const p = entryPoint(to, { random, bounds: BOUNDS })

        assert.ok(p.x >= 0 && p.x < BOUNDS.width && p.y >= 0 && p.y < BOUNDS.height)
        assert.ok(dist(p, to) <= 221)
    }
})

// ---- InteractionServer with a fake poi window and virtual clock ----------

function fakeWindow(width = 1200) {
    global.window = {
        getStore: (key, fallback) => {
            if (key === 'layout.webview') return { width, height: width * 0.6 }
            if (key === 'config.poi.appearance.zoom') return 1
            if (key === 'layout.webview.ref') return global.window.__viewRef

            return fallback
        },
        config: { get: (key, fallback) => fallback },
        __viewRef: null
    }
}

function makeServer(seed, width = 1200) {
    fakeWindow(width)

    const InteractionServer = require('../interaction-server')
    const server = new InteractionServer(0)
    const events = []
    let now = 0

    server._random = seeded(seed)
    server._sleep = ms => {
        now += ms

        return Promise.resolve()
    }

    const webContents = {
        sendInputEvent: event => events.push(Object.assign({ t: now }, event)),
        reload: () => {}
    }

    global.window.__viewRef = { getWebContents: () => webContents }

    return { server, events, clock: () => now }
}

function analyseClick(events, target) {
    const down = events.findIndex(e => e.type === 'mouseDown')
    const up = events.findIndex(e => e.type === 'mouseUp')
    const moves = events.slice(0, down)

    assert.ok(moves.length >= 1 && moves.every(e => e.type === 'mouseMove'))
    assert.equal(up, down + 1)
    assert.deepEqual({ x: moves[moves.length - 1].x, y: moves[moves.length - 1].y }, target)
    assert.deepEqual({ x: events[down].x, y: events[down].y }, target)
    assert.deepEqual({ x: events[up].x, y: events[up].y }, target)

    return {
        moves,
        moveMs: moves[moves.length - 1].t - moves[0].t,
        settleMs: events[down].t - moves[moves.length - 1].t,
        pressMs: events[up].t - events[down].t
    }
}

test('click: curved move, 0-100 ms settle, 60-150 ms press', async () => {
    for (let seed = 1; seed <= 300; seed += 1) {
        const { server, events, clock } = makeServer(seed)

        server.pointer = { x: 100, y: 650 }
        await server._click(900, 120)

        const r = analyseClick(events, { x: 900, y: 120 })

        assert.ok(r.moves.length >= MIN_STEPS && r.moves.length <= MAX_STEPS)
        // First move is a step away from the old position, not the target.
        assert.ok(dist(r.moves[0], { x: 100, y: 650 }) < dist({ x: 100, y: 650 }, { x: 900, y: 120 }) * 0.3)
        // moveMs excludes the delay before the first step, so it can be a
        // little under the 100 ms floor.
        assert.ok(r.moveMs <= MOVE_MAX_MS, `move ${r.moveMs}`)
        assert.ok(r.settleMs >= 0 && r.settleMs <= 100, `settle ${r.settleMs}`)
        assert.ok(r.pressMs >= 60 && r.pressMs <= 150, `press ${r.pressMs}`)
        // Whole click: <=30 pre + <=250 move + <=100 + <=150 + <=60 post.
        assert.ok(clock() <= 590, `total ${clock()}`)
        assert.deepEqual(server.pointer, { x: 900, y: 120 })
    }
})

test('click scales game coordinates to the webview size', async () => {
    const { server, events } = makeServer(7, 600)

    await server._click(400, 200)
    analyseClick(events, { x: 200, y: 100 })
})

test('consecutive commands continue from the last pointer position', async () => {
    const { server, events } = makeServer(8)

    await server._click(300, 300)
    const firstEnd = events.length
    await server._hover(800, 500)

    const hoverMoves = events.slice(firstEnd)
    assert.ok(hoverMoves.every(e => e.type === 'mouseMove'))
    assert.ok(dist(hoverMoves[0], { x: 300, y: 300 }) < 500 * 0.3)
    assert.deepEqual({ x: hoverMoves.at(-1).x, y: hoverMoves.at(-1).y }, { x: 800, y: 500 })
})

test('drag: moves to start, presses, curves to end with button held', async () => {
    const { server, events } = makeServer(9)

    server.pointer = { x: 600, y: 600 }
    await server._drag(200, 300, 900, 300)

    const down = events.findIndex(e => e.type === 'mouseDown')
    const up = events.findIndex(e => e.type === 'mouseUp')
    const dragMoves = events.slice(down + 1, up)

    assert.deepEqual({ x: events[down].x, y: events[down].y }, { x: 200, y: 300 })
    assert.deepEqual({ x: events[up].x, y: events[up].y }, { x: 900, y: 300 })
    assert.ok(dragMoves.length >= MIN_STEPS && dragMoves.length <= MAX_STEPS)
    assert.ok(dragMoves.every(e => e.type === 'mouseMove' && e.button === 'left'))
    assert.ok(events.slice(0, down).every(e => !e.button))
    assert.ok(dragMoves.some(e => e.y !== 300), 'drag path should curve')
})

test('scroll glides to the point and keeps the wheel direction', async () => {
    const { server, events } = makeServer(10)

    await server._scroll(500, 400, 3)

    const wheel = events.at(-1)
    assert.equal(wheel.type, 'mouseWheel')
    assert.equal(wheel.deltaY, -3)
    assert.deepEqual({ x: wheel.x, y: wheel.y }, { x: 500, y: 400 })
    assert.ok(events.slice(0, -1).every(e => e.type === 'mouseMove'))
})

test('invalid coordinates and scroll delta are still rejected', async () => {
    const { server } = makeServer(11)

    await assert.rejects(server._click('a', 1), /Invalid game coordinates/)
    await assert.rejects(server._scroll(1, 1, 0), /Invalid scroll delta/)
})

// ---- wire protocol over a real socket on an ephemeral port --------------

function connect(port) {
    return new Promise(resolve => {
        const socket = net.connect(port, '127.0.0.1', () => resolve(socket))
    })
}

function rpc(socket) {
    const pending = new Map()
    const decoder = new PacketDecoder((type, payload) => {
        assert.equal(type, JSON_PACKET)
        const msg = JSON.parse(payload.toString('utf8'))
        pending.get(msg.id)(msg)
    })

    socket.on('data', chunk => decoder.push(chunk))

    return command => new Promise(resolve => {
        pending.set(command.id, resolve)
        socket.write(encodeJson(command))
    })
}

test('protocol is unchanged and concurrent clicks do not interleave', async () => {
    const { server, events } = makeServer(12)

    // Real timers here, to check actual wall-clock timing once.
    server._sleep = ms => new Promise(resolve => setTimeout(resolve, ms))

    const tcp = server.start()
    await new Promise(resolve => tcp.once('listening', resolve))
    const port = tcp.address().port
    assert.notEqual(port, 38591)

    const socket = await connect(port)
    const call = rpc(socket)

    const hello = await call({ id: 1, type: 'hello' })
    assert.deepEqual(hello, {
        id: 1,
        type: 'hello',
        protocol: 1,
        capabilities: ['capture', 'click', 'hover', 'scroll', 'drag', 'refresh', 'quest_stats']
    })

    const started = Date.now()
    const [a, b] = await Promise.all([
        call({ id: 2, type: 'click', x: 100, y: 100 }),
        call({ id: 3, type: 'click', x: 1000, y: 600 })
    ])
    const elapsed = Date.now() - started

    assert.deepEqual(a, { id: 2, type: 'ok' })
    assert.deepEqual(b, { id: 3, type: 'ok' })

    const downs = events.map((e, i) => [e, i]).filter(([e]) => e.type === 'mouseDown')
    const ups = events.map((e, i) => [e, i]).filter(([e]) => e.type === 'mouseUp')
    assert.equal(downs.length, 2)
    // First click completes (down, up) before the second one's moves start.
    assert.equal(ups[0][1], downs[0][1] + 1)
    assert.deepEqual({ x: downs[0][0].x, y: downs[0][0].y }, { x: 100, y: 100 })
    assert.deepEqual({ x: downs[1][0].x, y: downs[1][0].y }, { x: 1000, y: 600 })
    assert.ok(events.slice(ups[0][1] + 1, downs[1][1]).every(e => e.type === 'mouseMove'))
    // Two clicks: each at most ~590 ms plus timer slack.
    assert.ok(elapsed < 1400, `elapsed ${elapsed}`)

    const err = await call({ id: 4, type: 'click', x: 'nope', y: 1 })
    assert.equal(err.type, 'error')

    socket.destroy()
    server.stop()
})

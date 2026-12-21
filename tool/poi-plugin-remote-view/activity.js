// Activity feed for the viewer: what kcauto is doing right now.
//
// Events come from three places, all in game coordinates (1200x720):
//   source "poi"    - commands kcauto sends to poi-plugin-interaction on 38591,
//                     seen by wrapping that plugin's _handleCommand (read-only:
//                     the command is passed through untouched).
//   source "kcauto" - intent kcauto reports itself to POST /api/activity
//                     (asset names, search regions, results, current module).
//   source "viewer" - input sent from this plugin's own viewer page.

const INTERACTION_KEY = '__kancolleInteractionServer'
const HOOK_KEY = '__remoteViewHook'
const BACKLOG_SIZE = 200
const MAX_BATCH = 50
const MAX_TEXT = 300

const POI_TYPES = ['click', 'hover', 'scroll', 'drag', 'capture', 'refresh']
const KCAUTO_TYPES = [
    'find', 'exists', 'wait', 'wait_vanish', 'click', 'hover', 'drag', 'scroll', 'module', 'note'
]

const num = (v, min, max) => {
    const n = Number(v)
    if (!Number.isFinite(n)) return undefined
    return Math.min(Math.max(Math.round(n), min), max)
}
const text = v => (v === undefined || v === null ? undefined : String(v).slice(0, MAX_TEXT))
const point = (x, y) => {
    const px = num(x, 0, 1199)
    const py = num(y, 0, 719)
    return px === undefined || py === undefined ? undefined : { x: px, y: py }
}
const region = r => {
    if (!r || typeof r !== 'object') return undefined
    const x = num(r.x, 0, 1199)
    const y = num(r.y, 0, 719)
    const w = num(r.w, 1, 1200)
    const h = num(r.h, 1, 720)
    if ([x, y, w, h].includes(undefined)) return undefined
    return { x, y, w, h }
}
const strip = obj => {
    for (const key of Object.keys(obj)) if (obj[key] === undefined) delete obj[key]
    return obj
}

class ActivityHub {
    constructor() {
        this.clients = new Set()
        this.backlog = []
        this.seq = 0
        this.module = null
        this.lastKcauto = 0
    }

    add(client) {
        this.clients.add(client)
        client.send({
            type: 'hello',
            module: this.module,
            kcautoSeenAt: this.lastKcauto || null,
            backlog: this.backlog
        })
    }

    remove(client) {
        this.clients.delete(client)
    }

    closeAll() {
        for (const client of this.clients) client.close(1001)
        this.clients.clear()
    }

    /** Stores and broadcasts one event; captures are broadcast only. */
    emit(event) {
        event = { seq: ++this.seq, at: Date.now(), ...event }
        if (event.type !== 'capture') {
            this.backlog.push(event)
            if (this.backlog.length > BACKLOG_SIZE) this.backlog.shift()
        }
        if (event.source === 'kcauto') {
            this.lastKcauto = event.at
            if (event.type === 'module') this.module = { name: event.name, text: event.text, at: event.at }
        }
        for (const client of this.clients) client.send({ type: 'activity', event })
        return event
    }

    // -- source "poi" ------------------------------------------------------
    poiStart(command) {
        if (!command || !POI_TYPES.includes(command.type)) return null
        const event = strip({
            source: 'poi',
            type: command.type,
            phase: 'start',
            ...(command.type === 'drag'
                ? { ...point(command.startX, command.startY), end: point(command.endX, command.endY) }
                : point(command.x, command.y)),
            deltaY: command.type === 'scroll' ? num(command.deltaY, -10000, 10000) : undefined
        })
        return this.emit(event)
    }

    poiEnd(start, error) {
        this.emit(strip({
            source: 'poi',
            type: start.type,
            phase: 'end',
            ref: start.seq,
            ms: Date.now() - start.at,
            error: error ? text(error.message || error) : undefined
        }))
    }

    // -- source "viewer" ---------------------------------------------------
    viewerInput(events) {
        for (const e of events) {
            if (!e || !['click', 'down', 'up', 'wheel'].includes(e.type)) continue
            this.emit(strip({ source: 'viewer', type: e.type, ...point(e.x, e.y) }))
        }
    }

    // -- source "kcauto" ---------------------------------------------------
    /** Validates a POST /api/activity body; returns how many events were kept. */
    kcautoReport(body) {
        const events = (Array.isArray(body) ? body : [body]).slice(0, MAX_BATCH)
        let kept = 0
        for (const e of events) {
            if (!e || !KCAUTO_TYPES.includes(e.type)) continue
            const target = e.target ? point(e.target.x, e.target.y) : undefined
            this.emit(strip({
                source: 'kcauto',
                type: e.type,
                name: text(e.name),
                asset: text(e.asset),
                region: region(e.region),
                target,
                end: e.end ? point(e.end.x, e.end.y) : undefined,
                match: region(e.match),
                result: typeof e.result === 'boolean' ? e.result : undefined,
                cached: e.cached === true ? true : undefined,
                count: num(e.count, 0, 100000),
                phase: ['start', 'end'].includes(e.phase) ? e.phase : undefined,
                ms: num(e.ms, 0, 3600000),
                text: text(e.text)
            }))
            kept += 1
        }
        return kept
    }
}

/**
 * Wraps poi-plugin-interaction's _handleCommand so its commands show up in the
 * feed. The interaction plugin may load after this one or restart its server,
 * so call this again from time to time; it only wraps an object once.
 */
function hookInteraction(hub) {
    const target = typeof window !== 'undefined' ? window[INTERACTION_KEY] : null
    if (!target || typeof target._handleCommand !== 'function') return false
    const existing = target[HOOK_KEY]
    if (existing) {
        existing.hub = hub
        return true
    }
    const hook = { hub, original: target._handleCommand }
    target[HOOK_KEY] = hook
    target._handleCommand = async function (socket, command) {
        let start = null
        try {
            start = hook.hub ? hook.hub.poiStart(command) : null
        } catch (error) { /* the feed must never break kcauto's commands */ }
        try {
            const result = await hook.original.call(this, socket, command)
            if (start) safe(() => hook.hub.poiEnd(start, null))
            return result
        } catch (error) {
            if (start) safe(() => hook.hub.poiEnd(start, error))
            throw error
        }
    }
    return true
}

/** Removes the wrapper if this hub still owns it. */
function unhookInteraction(hub) {
    const target = typeof window !== 'undefined' ? window[INTERACTION_KEY] : null
    const hook = target && target[HOOK_KEY]
    if (!hook || hook.hub !== hub) return
    target._handleCommand = hook.original
    delete target[HOOK_KEY]
}

function safe(fn) {
    try { fn() } catch (error) { /* ignore */ }
}

module.exports = { ActivityHub, hookInteraction, unhookInteraction }

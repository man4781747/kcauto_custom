const http = require('http')
const crypto = require('crypto')
const { URL } = require('url')
const viewerHtml = require('./viewer')

const GAME_WIDTH = 1200
const GAME_HEIGHT = 720
const BOUNDARY = 'kcframe'
const MAX_STREAM_CLIENTS = 4
const MAX_BODY_BYTES = 4096
const BUTTONS = ['left', 'middle', 'right']

/**
 * HTTP server that streams the KanColle webview as MJPEG and turns
 * POST /api/input requests into webContents.sendInputEvent calls.
 *
 * All input coordinates are game coordinates: (0, 0) is the top-left of the
 * game and (1200, 720) the bottom-right, whatever poi's zoom or layout is.
 */
class RemoteViewServer {
    constructor(options) {
        this.options = { ...options }
        this.server = null
        this.status = 'stopped'
        this.streamClients = new Set()
        this.captureTimer = null
        this.capturing = false
        this.lastFrame = null
        this.lastError = ''
        this.frameCount = 0
        // Input events run one after another so down/move/up keep their order.
        this.inputChain = Promise.resolve()
        this.pressedButton = null
    }

    // -- lifecycle ---------------------------------------------------------
    start() {
        if (this.server) return
        const { host, port } = this.options
        const server = http.createServer((req, res) => {
            this._handle(req, res).catch(error => {
                this._sendJson(res, 500, { error: error.message || String(error) })
            })
        })
        this.server = server
        this.status = `starting on ${host}:${port}`

        server.on('error', error => {
            console.error(`[Remote View] server error: ${error.message}`)
            if (this.server === server) this.status = `error: ${error.code || error.message}`
        })
        server.listen(port, host, () => {
            if (this.server === server) this.status = `listening on ${host}:${server.address().port}`
            console.log(`[Remote View] listening on ${host}:${server.address().port}`)
        })
    }

    stop() {
        clearTimeout(this.captureTimer)
        this.captureTimer = null
        for (const res of this.streamClients) res.destroy()
        this.streamClients.clear()
        if (this.server) {
            const server = this.server
            this.server = null
            server.close()
            // Keep-alive sockets would otherwise hold the port open.
            if (server.closeAllConnections) server.closeAllConnections()
        }
        this.status = 'stopped'
    }

    restart(options) {
        this.stop()
        this.options = { ...this.options, ...options }
        this.start()
    }

    getStatus() {
        return {
            status: this.status,
            viewers: this.streamClients.size,
            frames: this.frameCount,
            lastError: this.lastError
        }
    }

    // -- routing -----------------------------------------------------------
    async _handle(req, res) {
        const url = new URL(req.url, 'http://localhost')

        if (!this._authorized(req, url)) {
            this._sendJson(res, 401, { error: 'missing or wrong token' })
            return
        }

        if (req.method === 'GET' && url.pathname === '/') {
            res.writeHead(200, {
                'Content-Type': 'text/html; charset=utf-8',
                'Cache-Control': 'no-store'
            })
            res.end(viewerHtml({ width: GAME_WIDTH, height: GAME_HEIGHT }))
            return
        }
        if (req.method === 'GET' && url.pathname === '/stream') {
            this._openStream(req, res)
            return
        }
        if (req.method === 'GET' && url.pathname === '/snapshot.jpg') {
            const jpeg = await this._captureJpeg()
            res.writeHead(200, {
                'Content-Type': 'image/jpeg',
                'Content-Length': jpeg.length,
                'Cache-Control': 'no-store'
            })
            res.end(jpeg)
            return
        }
        if (req.method === 'GET' && url.pathname === '/api/status') {
            this._sendJson(res, 200, this.getStatus())
            return
        }
        if (req.method === 'POST' && url.pathname === '/api/input') {
            const body = await this._readJson(req)
            const events = Array.isArray(body) ? body : [body]
            await this._queueInput(events)
            this._sendJson(res, 200, { ok: true })
            return
        }
        this._sendJson(res, 404, { error: 'not found' })
    }

    _authorized(req, url) {
        const expected = String(this.options.token || '')
        if (!expected) return false
        const header = req.headers.authorization || ''
        const given = header.startsWith('Bearer ')
            ? header.slice(7)
            : url.searchParams.get('token') || ''
        const a = Buffer.from(given)
        const b = Buffer.from(expected)
        return a.length === b.length && crypto.timingSafeEqual(a, b)
    }

    // -- streaming ---------------------------------------------------------
    _openStream(req, res) {
        if (this.streamClients.size >= MAX_STREAM_CLIENTS) {
            this._sendJson(res, 503, { error: 'too many viewers' })
            return
        }
        res.writeHead(200, {
            'Content-Type': `multipart/x-mixed-replace; boundary=${BOUNDARY}`,
            'Cache-Control': 'no-store',
            Connection: 'close',
            Pragma: 'no-cache'
        })
        req.socket.setNoDelay(true)
        this.streamClients.add(res)
        const drop = () => this.streamClients.delete(res)
        res.on('close', drop)
        res.on('error', drop)

        // A new viewer sees the last frame at once instead of a blank image.
        if (this.lastFrame) this._writeFrame(res, this.lastFrame)
        if (!this.captureTimer && !this.capturing) this._tick()
    }

    async _tick() {
        this.captureTimer = null
        if (!this.server || this.streamClients.size === 0) return

        const started = Date.now()
        this.capturing = true
        try {
            const jpeg = await this._captureJpeg()
            this.lastFrame = jpeg
            this.lastError = ''
            for (const res of this.streamClients) this._writeFrame(res, jpeg)
        } catch (error) {
            this.lastError = error.message || String(error)
        } finally {
            this.capturing = false
        }

        if (!this.server || this.streamClients.size === 0) return
        const fps = Math.min(Math.max(Number(this.options.fps) || 10, 1), 30)
        const wait = Math.max(0, 1000 / fps - (Date.now() - started))
        // Retry slowly while the webview is not there (e.g. game reloading).
        this.captureTimer = setTimeout(() => this._tick(), this.lastError ? 1000 : wait)
    }

    _writeFrame(res, jpeg) {
        // A slow viewer skips frames instead of buffering without limit.
        if (res.writableLength > jpeg.length * 2) return
        res.write(
            `--${BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: ${jpeg.length}\r\n\r\n`
        )
        res.write(jpeg)
        res.write('\r\n')
    }

    async _captureJpeg() {
        let image = await this._captureNative()
        if (!image || image.isEmpty()) throw new Error('captured an empty frame')

        const scale = Math.min(Math.max(Number(this.options.scale) || 1, 0.25), 1)
        const width = Math.round(GAME_WIDTH * scale)
        if (image.getSize().width !== width) {
            image = image.resize({ width, height: Math.round(GAME_HEIGHT * scale), quality: 'good' })
        }
        const quality = Math.min(Math.max(Number(this.options.quality) || 70, 10), 100)
        this.frameCount += 1
        return image.toJPEG(quality)
    }

    // Same capture area as poi-plugin-interaction, so both see the same frame.
    async _captureNative() {
        const viewRef = this._getViewRef()
        const { width, height } = this._webviewSize()
        const ratio = typeof devicePixelRatio === 'number' ? devicePixelRatio : 1
        const rect = {
            x: 0,
            y: 0,
            width: Math.round(width * ratio),
            height: Math.round(height * ratio)
        }
        let image = await viewRef.capturePage(rect)
        if (!image || image.isEmpty()) image = await this._getWebContents().capturePage(rect)
        return image
    }

    // -- input -------------------------------------------------------------
    _queueInput(events) {
        const run = this.inputChain.then(() => this._applyEvents(events))
        // Keep the chain alive after a failed event.
        this.inputChain = run.catch(() => {})
        return run
    }

    async _applyEvents(events) {
        const webContents = this._getWebContents()
        for (const event of events) {
            await this._applyEvent(webContents, event || {})
        }
    }

    async _applyEvent(webContents, event) {
        const point = this._scalePoint(event.x, event.y)
        const button = BUTTONS.includes(event.button) ? event.button : 'left'

        switch (event.type) {
            case 'move':
                webContents.sendInputEvent({
                    type: 'mouseMove',
                    ...point,
                    ...(this.pressedButton ? { button: this.pressedButton } : {})
                })
                break
            case 'down':
                this.pressedButton = button
                webContents.sendInputEvent({ type: 'mouseDown', ...point, button, clickCount: 1 })
                break
            case 'up':
                this.pressedButton = null
                webContents.sendInputEvent({ type: 'mouseUp', ...point, button, clickCount: 1 })
                break
            case 'click':
                webContents.sendInputEvent({ type: 'mouseMove', ...point })
                await delay(randomInt(40, 100))
                webContents.sendInputEvent({ type: 'mouseDown', ...point, button, clickCount: 1 })
                await delay(randomInt(60, 140))
                webContents.sendInputEvent({ type: 'mouseUp', ...point, button, clickCount: 1 })
                break
            case 'wheel': {
                const deltaY = Number(event.deltaY)
                if (!Number.isFinite(deltaY) || deltaY === 0) throw new Error('invalid wheel delta')
                // Browser wheel: positive = down. Electron mouseWheel: negative = down.
                webContents.sendInputEvent({ type: 'mouseWheel', ...point, deltaX: 0, deltaY: -deltaY })
                break
            }
            default:
                throw new Error(`unknown input type: ${event.type}`)
        }
    }

    _scalePoint(x, y) {
        x = Number(x)
        y = Number(y)
        if (!Number.isFinite(x) || !Number.isFinite(y)) throw new Error('invalid game coordinates')
        x = Math.min(Math.max(x, 0), GAME_WIDTH - 1)
        y = Math.min(Math.max(y, 0), GAME_HEIGHT - 1)

        const { width } = this._webviewSize()
        const zoom = window.getStore('config.poi.appearance.zoom', 1) || 1
        const scale = Math.floor(width * zoom) / GAME_WIDTH
        return { x: Math.round(x * scale), y: Math.round(y * scale) }
    }

    // -- poi helpers -------------------------------------------------------
    _webviewSize() {
        const dimensions = window.getStore('layout.webview')
        const isolate = window.config.get('poi.layout.isolate', false)
        return {
            width: isolate ? dimensions.windowWidth : dimensions.width,
            height: isolate ? dimensions.windowHeight : dimensions.height
        }
    }

    _getViewRef() {
        const viewRef = window.getStore('layout.webview.ref')
        if (!viewRef) throw new Error('the KanColle webview is not ready')
        return viewRef
    }

    _getWebContents() {
        const webContents = this._getViewRef().getWebContents()
        if (!webContents) throw new Error('the KanColle web contents are not ready')
        return webContents
    }

    // -- http helpers ------------------------------------------------------
    _readJson(req) {
        return new Promise((resolve, reject) => {
            let size = 0
            const chunks = []
            req.on('data', chunk => {
                size += chunk.length
                if (size > MAX_BODY_BYTES) {
                    reject(new Error('request body too large'))
                    req.destroy()
                    return
                }
                chunks.push(chunk)
            })
            req.on('end', () => {
                try {
                    resolve(JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}'))
                } catch (error) {
                    reject(new Error('invalid JSON body'))
                }
            })
            req.on('error', reject)
        })
    }

    _sendJson(res, code, body) {
        if (res.headersSent) {
            res.end()
            return
        }
        res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
        res.end(JSON.stringify(body))
    }
}

function randomInt(min, max) {
    return Math.floor(Math.random() * (max - min + 1)) + min
}

function delay(ms) {
    return new Promise(resolve => setTimeout(resolve, ms))
}

module.exports = RemoteViewServer

const net = require('net')
const { buildPath, entryPoint } = require('./mouse-path')
const {
    JSON_PACKET,
    PacketDecoder,
    encodeJson,
    encodeFrame
} = require('./protocol')

const GAME_WIDTH = 1200
const GAME_HEIGHT = 720

class InteractionServer {
    constructor(port = 38591) {
        this.port = port
        this.server = null
        this.client = null
        this.status = 'stopped'
        // Last pointer position we sent (webview pixels); null until the
        // first pointer command, then every move starts from here.
        this.pointer = null
        this._inputChain = Promise.resolve()
        // Optional CursorOverlay mirroring every pointer event (see
        // cursor-overlay.js); drawn in poi's window, never in the game page.
        this.overlay = null
        // Overridable for offline tests.
        this._random = Math.random
        this._sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
    }

    start() {
        if (this.server) return this.server

            const server = net.createServer(socket => this._accept(socket))
            this.server = server
            this.status = `starting on 127.0.0.1:${this.port}`

            server.on('error', error => {
                console.error(`[API Forwarder] interaction server error: ${error.message}`)

                if (this.server === server) {
                    this.status = `error: ${error.code || error.message}`
                }
            })

            server.listen(this.port, '127.0.0.1', () => {
                const port = server.address().port

                if (this.server === server) {
                    this.status = `listening on 127.0.0.1:${port}`
                }

                console.log(`[API Forwarder] interaction service listening on 127.0.0.1:${port}`)
            })

            return server
    }

    stop() {
        if (this.client) {
            this.client.destroy()
            this.client = null
        }

        if (this.server) {
            const server = this.server
            this.server = null

            if (server.listening) server.close()
        }

        this.status = 'stopped'
    }

    restart(port) {
        this.stop()
        this.port = port
        this.start()
    }

    getStatus() {
        return this.status
    }

    /**
     * Generate a random integer within an inclusive range.
     */
    _randomInt(min, max) {
        return Math.floor(this._random() * (max - min + 1)) + min
    }

    /**
     * Wait for a randomized duration.
     */
    _randomDelay(min, max) {
        const delay = this._randomInt(min, max)

        return delay > 0 ? this._sleep(delay) : Promise.resolve()
    }

    _accept(socket) {
        if (this.client) {
            this.client.destroy()
        }

        this.client = socket
        socket.setNoDelay(true)

        const decoder = new PacketDecoder((type, payload) => {
            if (type !== JSON_PACKET) {
                throw new Error('Commands must use JSON packets')
            }

            const command = JSON.parse(payload.toString('utf8'))

            this._handleCommand(socket, command).catch(error => {
                this._sendError(socket, command.id, error)
            })
        })

        socket.on('data', chunk => {
            try {
                decoder.push(chunk)
            } catch (error) {
                this._sendError(socket, 0, error)
                socket.destroy()
            }
        })

        socket.on('close', () => {
            if (this.client === socket) {
                this.client = null
            }
        })

        socket.on('error', () => {})
    }

    async _handleCommand(socket, command) {
        const id = Number(command.id)

        if (!Number.isInteger(id) || id < 1) {
            throw new Error('Invalid request id')
        }

        switch (command.type) {
            case 'hello':
                this._sendJson(socket, {
                    id,
                    type: 'hello',
                    protocol: 1,
                    capabilities: [
                        'capture',
                        'click',
                        'hover',
                        'scroll',
                        'drag',
                        'refresh',
                        'quest_stats'
                    ]
                })
                break

            case 'ping':
                this._sendJson(socket, {
                    id,
                    type: 'pong'
                })
                break

            case 'capture':
                await this._capture(socket, id)
                break

            case 'click':
                await this._enqueueInput(() => this._click(command.x, command.y))
                this._sendJson(socket, { id, type: 'ok' })
                break

            case 'hover':
                await this._enqueueInput(() => this._hover(command.x, command.y))
                this._sendJson(socket, { id, type: 'ok' })
                break

            case 'scroll':
                await this._enqueueInput(() => this._scroll(
                    command.x,
                    command.y,
                    command.deltaY
                ))
                this._sendJson(socket, { id, type: 'ok' })
                break

            case 'drag':
                await this._enqueueInput(() => this._drag(
                    command.startX,
                    command.startY,
                    command.endX,
                    command.endY
                ))
                this._sendJson(socket, { id, type: 'ok' })
                break

            case 'refresh':
                this._getWebContents().reload()
                this._sendJson(socket, { id, type: 'ok' })
                break

            case 'quest_stats':
                this._sendJson(socket, {
                    id,
                    type: 'quest_stats',
                    data: this._getQuestStats()
                })
                break

            default:
                throw new Error(`Unknown command: ${command.type}`)
        }
    }

    async _capture(socket, requestId) {
        const viewRef = this._getViewRef()
        const dimensions = window.getStore('layout.webview')
        const isolate = window.config.get('poi.layout.isolate', false)
        const width = isolate ? dimensions.windowWidth : dimensions.width
        const height = isolate ? dimensions.windowHeight : dimensions.height
        const ratio = typeof devicePixelRatio === 'number' ? devicePixelRatio : 1

        const rect = {
            x: 0,
            y: 0,
            width: Math.round(width * ratio),
            height: Math.round(height * ratio)
        }

        let image = await viewRef.capturePage(rect)

        if (!image || image.isEmpty()) {
            image = await this._getWebContents().capturePage(rect)
        }

        socket.write(
            encodeFrame(
                requestId,
                image.getSize().width,
                        image.getSize().height,
                        image.getBitmap()
            )
        )
    }

    /**
     * Run pointer actions one at a time so two commands never interleave
     * their mouse events (each trajectory starts where the last one ended).
     */
    _enqueueInput(action) {
        const run = this._inputChain.then(action, action)

        this._inputChain = run.catch(() => {})

        return run
    }

    setOverlay(overlay) {
        if (this.overlay && this.overlay !== overlay) this.overlay.destroy()

        this.overlay = overlay || null
    }

    _send(webContents, event) {
        webContents.sendInputEvent(event)

        if (event.type === 'mouseMove' || event.type === 'mouseDown' ||
            event.type === 'mouseUp' || event.type === 'mouseWheel') {
            this.pointer = { x: event.x, y: event.y }

            // CursorOverlay.handle never throws.
            if (this.overlay) this.overlay.handle(event)
        }
    }

    /**
     * Move the pointer to `target` along a curved, eased path (about 8-25
     * mouseMove events over 100-250 ms). `pathOptions` can override the
     * duration range; `button` keeps a button held (drag).
     */
    async _moveTo(webContents, target, pathOptions = {}, button) {
        const bounds = this._viewBounds()
        const options = Object.assign({ random: this._random, bounds }, pathOptions)
        const from = this.pointer || entryPoint(target, options)
        const path = buildPath(from, target, options)

        for (const point of path) {
            if (point.delay > 0) await this._sleep(point.delay)

            const event = { type: 'mouseMove', x: point.x, y: point.y }

            if (button) event.button = button

            this._send(webContents, event)
        }
    }

    /**
     * Click: glide to the target, pause 0-100 ms, then press for 60-150 ms.
     */
    async _click(x, y) {
        const point = this._scalePoint(x, y)
        const webContents = this._getWebContents()

        await this._randomDelay(0, 30)
        await this._moveTo(webContents, point)
        await this._randomDelay(0, 100)

        this._send(webContents, {
            type: 'mouseDown',
            x: point.x,
            y: point.y,
            button: 'left',
            clickCount: 1
        })

        await this._randomDelay(60, 150)

        this._send(webContents, {
            type: 'mouseUp',
            x: point.x,
            y: point.y,
            button: 'left',
            clickCount: 1
        })

        await this._randomDelay(20, 60)
    }

    /**
     * Glide the pointer to the target without clicking.
     */
    async _hover(x, y) {
        const point = this._scalePoint(x, y)
        const webContents = this._getWebContents()

        await this._randomDelay(0, 30)
        await this._moveTo(webContents, point)
    }

    /**
     * Glide to the scroll position, then send one wheel event.
     */
    async _scroll(x, y, deltaY) {
        if (!Number.isFinite(Number(deltaY)) || Number(deltaY) === 0) {
            throw new Error('Invalid scroll delta')
        }

        const point = this._scalePoint(x, y)
        const webContents = this._getWebContents()

        await this._randomDelay(0, 30)
        await this._moveTo(webContents, point)
        await this._randomDelay(30, 100)

        this._send(webContents, {
            type: 'mouseWheel',
            x: point.x,
            y: point.y,
            deltaX: 0,
            deltaY: -Number(deltaY)
        })

        await this._randomDelay(60, 180)
    }

    /**
     * Drag: glide to the start, press, drag along a curve to the end
     * (a little slower than a free move: 200-450 ms), release.
     */
    async _drag(startX, startY, endX, endY) {
        const start = this._scalePoint(startX, startY)
        const end = this._scalePoint(endX, endY)
        const webContents = this._getWebContents()

        await this._randomDelay(0, 30)
        await this._moveTo(webContents, start)
        await this._randomDelay(0, 100)

        this._send(webContents, {
            type: 'mouseDown',
            x: start.x,
            y: start.y,
            button: 'left',
            clickCount: 1
        })

        await this._randomDelay(60, 140)
        await this._moveTo(webContents, end, { minMs: 200, maxMs: 450 }, 'left')
        await this._randomDelay(40, 110)

        this._send(webContents, {
            type: 'mouseUp',
            x: end.x,
            y: end.y,
            button: 'left',
            clickCount: 1
        })

        await this._randomDelay(20, 60)
    }

    _getScale() {
        const dimensions = window.getStore('layout.webview')
        const isolate = window.config.get('poi.layout.isolate', false)
        const width = isolate ? dimensions.windowWidth : dimensions.width
        const zoom = window.getStore('config.poi.appearance.zoom', 1) || 1

        return Math.floor(width * zoom) / GAME_WIDTH
    }

    /**
     * Size of the game area in webview pixels.
     */
    _viewBounds() {
        const scale = this._getScale()

        return {
            width: Math.round(GAME_WIDTH * scale),
            height: Math.round(GAME_HEIGHT * scale)
        }
    }

    _scalePoint(x, y) {
        if (!Number.isFinite(Number(x)) || !Number.isFinite(Number(y))) {
            throw new Error('Invalid game coordinates')
        }

        const scale = this._getScale()

        return {
            x: Math.round(Number(x) * scale),
            y: Math.round(Number(y) * scale)
        }
    }

    _getViewRef() {
        const viewRef = window.getStore('layout.webview.ref')

        if (!viewRef) {
            throw new Error('The KanColle webview is not ready')
        }

        return viewRef
    }

    _getWebContents() {
        const webContents = this._getViewRef().getWebContents()

        if (!webContents) {
            throw new Error('The KanColle web contents are not ready')
        }

        return webContents
    }

    _getQuestStats() {
        const store = window.getStore()

        return (store && store.info && store.info.quests) || {}
    }

    _sendJson(socket, message) {
        socket.write(encodeJson(message))
    }

    _sendError(socket, requestId, error) {
        if (!socket.destroyed) {
            this._sendJson(socket, {
                id: Number(requestId) || 0,
                           type: 'error',
                           message: error.message || String(error)
            })
        }
    }
}

module.exports = InteractionServer

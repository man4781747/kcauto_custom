const crypto = require('crypto')

// Minimal server-side WebSocket (RFC 6455), enough for pushing JSON to the
// viewer. The server only sends text frames; from the client it handles
// close and ping and ignores everything else.

const GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
const MAX_CLIENT_FRAME = 4096
// A client this far behind is dropped instead of buffering without limit.
const MAX_BUFFERED = 1024 * 1024
const PING_INTERVAL = 25000

function isUpgradeRequest(req) {
    return String(req.headers.upgrade || '').toLowerCase() === 'websocket'
}

function frame(opcode, payload) {
    const length = payload.length
    let header
    if (length < 126) {
        header = Buffer.from([0x80 | opcode, length])
    } else if (length < 65536) {
        header = Buffer.alloc(4)
        header[0] = 0x80 | opcode
        header[1] = 126
        header.writeUInt16BE(length, 2)
    } else {
        header = Buffer.alloc(10)
        header[0] = 0x80 | opcode
        header[1] = 127
        header.writeBigUInt64BE(BigInt(length), 2)
    }
    return Buffer.concat([header, payload])
}

class WsClient {
    constructor(socket, onClose) {
        this.socket = socket
        this.onClose = onClose
        this.closed = false
        this.buffer = Buffer.alloc(0)
        socket.setNoDelay(true)
        socket.on('data', chunk => this._onData(chunk))
        socket.on('close', () => this._finish())
        socket.on('error', () => this._finish())
        this.pingTimer = setInterval(() => this._write(frame(0x9, Buffer.alloc(0))), PING_INTERVAL)
    }

    send(message) {
        if (this.closed) return
        if (this.socket.writableLength > MAX_BUFFERED) {
            this.close(1008)
            return
        }
        this._write(frame(0x1, Buffer.from(JSON.stringify(message), 'utf8')))
    }

    close(code = 1000) {
        if (this.closed) return
        const payload = Buffer.alloc(2)
        payload.writeUInt16BE(code, 0)
        this._write(frame(0x8, payload))
        this.socket.end()
        this._finish()
    }

    _write(data) {
        if (!this.closed && this.socket.writable) this.socket.write(data)
    }

    _finish() {
        if (this.closed) return
        this.closed = true
        clearInterval(this.pingTimer)
        this.socket.destroy()
        if (this.onClose) this.onClose(this)
    }

    _onData(chunk) {
        this.buffer = Buffer.concat([this.buffer, chunk])
        while (this.buffer.length >= 2) {
            const opcode = this.buffer[0] & 0x0f
            const masked = (this.buffer[1] & 0x80) !== 0
            let length = this.buffer[1] & 0x7f
            let offset = 2
            if (length === 126) {
                if (this.buffer.length < 4) return
                length = this.buffer.readUInt16BE(2)
                offset = 4
            } else if (length === 127) {
                // Nothing the viewer sends is this large.
                this.close(1009)
                return
            }
            if (!masked || length > MAX_CLIENT_FRAME) {
                this.close(!masked ? 1002 : 1009)
                return
            }
            if (this.buffer.length < offset + 4 + length) return
            const mask = this.buffer.subarray(offset, offset + 4)
            const payload = Buffer.from(this.buffer.subarray(offset + 4, offset + 4 + length))
            for (let i = 0; i < payload.length; i++) payload[i] ^= mask[i % 4]
            this.buffer = this.buffer.subarray(offset + 4 + length)

            if (opcode === 0x8) {
                this.close(1000)
                return
            }
            if (opcode === 0x9) this._write(frame(0xa, payload))
        }
    }
}

/**
 * Completes the handshake on an 'upgrade' socket. Returns a WsClient, or
 * null after answering 400 when the request is not a valid WebSocket one.
 */
function acceptUpgrade(req, socket, onClose) {
    const key = req.headers['sec-websocket-key']
    if (!key || req.headers['sec-websocket-version'] !== '13') {
        socket.end('HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n')
        return null
    }
    const accept = crypto.createHash('sha1').update(key + GUID).digest('base64')
    socket.write(
        'HTTP/1.1 101 Switching Protocols\r\n' +
        'Upgrade: websocket\r\n' +
        'Connection: Upgrade\r\n' +
        `Sec-WebSocket-Accept: ${accept}\r\n\r\n`
    )
    return new WsClient(socket, onClose)
}

function rejectUpgrade(socket, code, text) {
    socket.end(`HTTP/1.1 ${code} ${text}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`)
}

module.exports = { acceptUpgrade, rejectUpgrade, isUpgradeRequest }

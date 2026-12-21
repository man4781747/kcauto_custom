const React = require('react')
const os = require('os')
const crypto = require('crypto')
const RemoteViewServer = require('./server')

const GLOBAL_KEY = '__kancolleRemoteViewServer'
const CONFIG_PREFIX = 'plugin.remoteView.'
const DEFAULTS = {
    host: '127.0.0.1',
    port: 38600,
    fps: 10,
    quality: 70,
    scale: 1,
    token: ''
}

const configGet = key => (window.config ? window.config.get(CONFIG_PREFIX + key, DEFAULTS[key]) : DEFAULTS[key])
const configSet = (key, value) => window.config && window.config.set(CONFIG_PREFIX + key, value)
const newToken = () => crypto.randomBytes(16).toString('hex')

const loadOptions = () => {
    const options = {}
    for (const key of Object.keys(DEFAULTS)) options[key] = configGet(key)
    if (!options.token) {
        options.token = newToken()
        configSet('token', options.token)
    }
    return options
}

const startServer = () => {
    if (window[GLOBAL_KEY]) window[GLOBAL_KEY].stop()
    const server = new RemoteViewServer(loadOptions())
    server.start()
    window[GLOBAL_KEY] = server
    return server
}

const stopServer = () => {
    if (window[GLOBAL_KEY]) {
        window[GLOBAL_KEY].stop()
        window[GLOBAL_KEY] = null
    }
}

const getServer = () => window[GLOBAL_KEY] || startServer()

// Addresses a browser can use to reach the server.
const viewerUrls = ({ host, port, token }) => {
    const hosts = []
    if (host === '0.0.0.0' || host === '::') {
        hosts.push('127.0.0.1')
        for (const list of Object.values(os.networkInterfaces())) {
            for (const net of list || []) {
                if (net.family === 'IPv4' && !net.internal) hosts.push(net.address)
            }
        }
    } else {
        hosts.push(host)
    }
    return hosts.map(h => `http://${h}:${port}/?token=${token}`)
}

startServer()

const inputStyle = {
    width: '120px',
    padding: '4px',
    fontSize: '13px',
    borderRadius: '4px',
    border: '1px solid #555',
    backgroundColor: '#222',
    color: '#fff'
}

class RemoteViewPlugin extends React.Component {
    constructor(props) {
        super(props)
        this.state = { options: loadOptions(), status: getServer().getStatus() }
    }

    componentDidMount() {
        this.timer = setInterval(() => {
            const server = window[GLOBAL_KEY]
            this.setState({ status: server ? server.getStatus() : { status: 'stopped' } })
        }, 1000)
    }

    componentWillUnmount() {
        clearInterval(this.timer)
    }

    // fps / quality / scale apply live; host / port / token need a restart.
    update(key, value) {
        const options = { ...this.state.options, [key]: value }
        this.setState({ options })
        configSet(key, value)
        const server = getServer()
        if (key === 'host' || key === 'port' || key === 'token') {
            server.restart(options)
        } else {
            server.options[key] = value
        }
    }

    field(label, key, props, parse = v => v) {
        return React.createElement(
            'div',
            { style: { display: 'flex', alignItems: 'center', gap: '10px', margin: '6px 0' } },
            React.createElement('label', { style: { width: '90px', fontSize: '12px', fontWeight: 'bold' } }, label),
            React.createElement('input', {
                ...props,
                value: this.state.options[key],
                style: inputStyle,
                onChange: e => {
                    const value = parse(e.target.value)
                    if (value !== '' && value !== null) this.update(key, value)
                }
            })
        )
    }

    render() {
        const { options, status } = this.state
        const listening = String(status.status).startsWith('listening')
        const num = v => {
            const n = Number(v)
            return Number.isFinite(n) && v !== '' ? n : null
        }
        const exposed = options.host !== '127.0.0.1' && options.host !== 'localhost'

        return React.createElement(
            'div',
            { style: { padding: '15px', fontFamily: 'sans-serif' } },
            React.createElement('h3', { style: { margin: '0 0 10px 0' } }, 'Remote View'),
            React.createElement(
                'p',
                { style: { fontSize: '13px', color: listening ? '#7fd17f' : '#ffb36b' } },
                `● ${status.status} · viewers: ${status.viewers || 0} · frames: ${status.frames || 0}`,
                status.lastError ? ` · last error: ${status.lastError}` : ''
            ),
            this.field('Host', 'host', { type: 'text' }),
            this.field('Port', 'port', { type: 'number', min: 1024, max: 65535 }, num),
            this.field('FPS', 'fps', { type: 'number', min: 1, max: 30 }, num),
            this.field('JPEG quality', 'quality', { type: 'number', min: 10, max: 100 }, num),
            this.field('Scale', 'scale', { type: 'number', min: 0.25, max: 1, step: 0.05 }, num),
            React.createElement(
                'p',
                { style: { fontSize: '11px', color: '#999' } },
                'Host 127.0.0.1 = this computer only; 0.0.0.0 = every network interface.'
            ),
            exposed && React.createElement(
                'p',
                { style: { fontSize: '12px', color: '#ffb36b' } },
                'Anyone with the URL below can see and click the game. Keep the token secret, ' +
                'and do not expose this port to the internet without a VPN or tunnel.'
            ),
            React.createElement('hr', { style: { border: 0, borderTop: '1px solid #ccc', margin: '12px 0' } }),
            React.createElement('div', { style: { fontSize: '12px', fontWeight: 'bold' } }, 'Viewer URL'),
            ...viewerUrls(options).map(url =>
                React.createElement(
                    'div',
                    { key: url, style: { fontFamily: 'monospace', fontSize: '12px', userSelect: 'text', margin: '4px 0' } },
                    url
                )
            ),
            React.createElement(
                'button',
                {
                    style: { marginTop: '8px' },
                    onClick: () => this.update('token', newToken())
                },
                'Regenerate token'
            )
        )
    }
}

module.exports = {
    reactClass: RemoteViewPlugin,
    pluginDidLoad: () => {
        const server = window[GLOBAL_KEY]
        if (!server || server.getStatus().status === 'stopped') startServer()
    },
    pluginWillUnload: stopServer
}

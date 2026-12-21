# poi-plugin-remote-view

A [poi](https://github.com/poooi/poi) plugin that streams the KanColle screen
over HTTP and accepts mouse input from a browser.

It runs next to `poi-plugin-interaction` (the service kcauto uses on port
38591) and does not touch it: this plugin captures the game webview inside poi
by itself and listens on its own port (default `38600`). Watching the stream
never disconnects kcauto.

## Install

The plugin has no dependencies, so copy the folder into poi's plugin directory
and restart poi:

```bash
cp -r tool/poi-plugin-remote-view ~/.config/poi/plugins/node_modules/
```

| OS      | poi plugin directory                             |
|---------|--------------------------------------------------|
| Linux   | `~/.config/poi/plugins/node_modules/`            |
| Windows | `%APPDATA%\poi\plugins\node_modules\`            |
| macOS   | `~/Library/Application Support/poi/plugins/node_modules/` |

Copy the folder again and restart poi after updating it.

Restarting poi drops every connection to it. Stop kcauto first, or it will
crash when its connection on 38591 goes away.

## Open the viewer

Open the **Remote View** panel in poi and copy the URL under *Viewer URL*
(`http://127.0.0.1:38600/?token=...`) into a browser.

On Linux you can also open it from a terminal without printing the token:

```bash
xdg-open "http://127.0.0.1:38600/?token=$(grep -A3 'remoteView:' ~/.config/poi/config.cson | grep -oP "token:\s*'\K[0-9a-f]+")"
```

The viewer page opens in **read-only** mode: it only shows the screen and
sends nothing to the game. Untick *read-only* to click, drag and scroll on the
image; *send hover* controls whether plain mouse movement is sent as well.

Input from the browser drives the same game kcauto drives. Stay in read-only
mode while kcauto is running.

## Settings

All settings live in the plugin panel and are stored in poi's config under
`plugin.remoteView.*`.

| Setting      | Default     | Notes |
|--------------|-------------|-------|
| Host         | `127.0.0.1` | `127.0.0.1` = this computer only. `0.0.0.0` = every network interface. |
| Port         | `38600`     | |
| FPS          | `10`        | 1–30. The real rate is capped by how fast poi can capture (about 8 fps at 1200×720). |
| JPEG quality | `70`        | 10–100. |
| Scale        | `1`         | 0.25–1. Size of the streamed image relative to 1200×720. |
| Token        | random      | Created on first start; *Regenerate token* replaces it. |

Host, port and token changes restart the server. FPS, quality and scale apply
at once.

## Security

- Every request needs the token: `?token=<token>` in the URL or an
  `Authorization: Bearer <token>` header. Without it the server answers 401.
- Anyone with the URL can see and control the game. Keep the token out of
  files you commit or share.
- Keep Host at `127.0.0.1`. To watch from another device, use an SSH tunnel
  instead of opening the port:

  ```bash
  ssh -L 38600:127.0.0.1:38600 <this-computer>
  ```

  Never expose the port to the internet.

## HTTP API

All coordinates are game coordinates: `(0, 0)` is the top-left of the game and
`(1199, 719)` the bottom-right, whatever poi's zoom or layout is. These are
the same coordinates kcauto uses.

| Method | Path            | Returns |
|--------|-----------------|---------|
| GET    | `/`             | The viewer page. |
| GET    | `/stream`       | MJPEG stream (`multipart/x-mixed-replace`). Works as an `<img>` source. At most 4 viewers at a time. |
| GET    | `/snapshot.jpg` | One JPEG frame. |
| GET    | `/api/status`   | `{"status", "viewers", "frames", "lastError"}` |
| POST   | `/api/input`    | Sends mouse input. Body: one event or an array of events. Answers `{"ok": true}`. |

Input events, applied in order:

| `type`  | Fields                    | Effect |
|---------|---------------------------|--------|
| `click` | `x`, `y`, `button`?       | Move, press and release with short random delays. |
| `move`  | `x`, `y`                  | Move the pointer (keeps the pressed button during a drag). |
| `down`  | `x`, `y`, `button`?       | Press a button. |
| `up`    | `x`, `y`, `button`?       | Release a button. |
| `wheel` | `x`, `y`, `deltaY`        | Scroll. Positive `deltaY` scrolls down, as in a browser. |

`button` is `left` (default), `middle` or `right`.

Example:

```bash
TOKEN=...   # from the plugin panel
curl -o shot.jpg -H "Authorization: Bearer $TOKEN" http://127.0.0.1:38600/snapshot.jpg
curl -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"type": "click", "x": 600, "y": 360}' http://127.0.0.1:38600/api/input
```

## Known limits

- Capture uses Electron's `capturePage`. If poi's window is minimized the
  frame may be empty or stale; the stream then retries once a second and
  `/api/status` shows the error.
- Only mouse input is supported; there is no keyboard input.

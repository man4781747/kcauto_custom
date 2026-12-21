# poi-plugin-interaction

Capture screenshots and send clicks, hovers, scrolls and drags to the KanColle game view

The interaction service listens on `127.0.0.1:38591` by default and supports
game-view capture, mouse click/hover/scroll/drag, refresh, and POI quest data.

## kcauto fork (`1.0.5-kcauto.2`)

Forked from [XVs32/poi-plugin-interaction](https://github.com/XVs32/poi-plugin-interaction)
1.0.5 for kcauto_custom. The command protocol (names, parameters and
replies) is unchanged, so kcauto needs no changes.

Pointer changes:

- The plugin remembers the last pointer position. `click`, `hover`,
  `scroll` and `drag` now glide there along a randomly bent cubic Bézier
  curve with minimum-jerk easing (slow start, fast middle, slow stop):
  8-25 `mouseMove` events depending on distance, 100-250 ms in total
  (drag segment with the button held: 200-450 ms). The very first command
  starts from a random point 80-220 px from the target.
- Click timing: 0-30 ms before moving (was 100-300 ms), 0-100 ms between
  arriving and `mouseDown` (was 40-120 ms), 60-150 ms press (unchanged),
  20-60 ms after release (was 50-180 ms).
- Pointer commands are queued so two concurrent commands never interleave
  their mouse events.

Trajectory math lives in `mouse-path.js` (no poi/Electron dependency).

### Virtual cursor overlay (`1.0.5-kcauto.2`)

Every `mouseMove` / `mouseDown` / `mouseUp` / `mouseWheel` the plugin sends
is mirrored by a small cursor drawn over the game: a ripple on press, a
different colour while the button is held (drag), and a fade-out after 3 s
without input. See `cursor-overlay.js`.

- It is drawn in poi's own window DOM (a `position: fixed` element in the
  host `<body>`, aligned to the `<webview>`'s `getBoundingClientRect()` and
  re-aligned on resize / scroll). Nothing is injected into the game page,
  so `capturePage()` screenshots (this plugin's `capture`, remote-view)
  never contain it.
- `pointer-events: none`: it never intercepts your own mouse.
- On by default. Turn it off with the checkbox in the plugin settings
  (`plugin.interaction.cursorOverlay`), or force it with the environment
  variable `KCAUTO_CURSOR_OVERLAY=0` / `1` when starting poi. When off, no
  overlay DOM is created at all.

Offline tests (plain node, no poi; the socket test uses an ephemeral port):

```
npm test        # or: node --test test/*.test.js
```

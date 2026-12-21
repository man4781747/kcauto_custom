/**
 * Human-like pointer trajectories (kcauto fork).
 *
 * Pure functions with no Electron / poi dependency so they can be tested
 * offline with plain node. All coordinates are webview pixels.
 */

// Move timing (ms) and step count limits for a single pointer movement.
const MOVE_MIN_MS = 100
const MOVE_MAX_MS = 250
const MIN_STEPS = 8
const MAX_STEPS = 25

// Distances below this (px) are treated as "already there".
const STILL_DISTANCE = 2

const clamp = (value, min, max) => Math.min(Math.max(value, min), max)

const randomBetween = (random, min, max) => min + ((max - min) * random())

/**
 * Minimum-jerk easing: starts slow, accelerates, then decelerates into the
 * target (zero velocity and acceleration at both ends).
 */
const ease = t => t * t * t * (10 + (t * ((6 * t) - 15)))

const cubicBezier = (p0, p1, p2, p3, t) => {
    const u = 1 - t

    return (u * u * u * p0) +
        (3 * u * u * t * p1) +
        (3 * u * t * t * p2) +
        (t * t * t * p3)
}

/**
 * Number of mouseMove events for a movement of the given length.
 */
function stepCount(distance, random = Math.random) {
    const base = MIN_STEPS + (distance / 45)
    const jitter = randomBetween(random, -1.5, 1.5)

    return Math.round(clamp(base + jitter, MIN_STEPS, MAX_STEPS))
}

/**
 * Total duration (ms) for a movement of the given length.
 */
function moveDuration(distance, random = Math.random, options = {}) {
    const minMs = options.minMs !== undefined ? options.minMs : MOVE_MIN_MS
    const maxMs = options.maxMs !== undefined ? options.maxMs : MOVE_MAX_MS
    const base = minMs + ((maxMs - minMs) * clamp(distance / 900, 0, 1))
    const jitter = randomBetween(random, -25, 25)

    return Math.round(clamp(base + jitter, minMs, maxMs))
}

/**
 * Build a curved path from `from` to `to`.
 *
 * Returns `[{ x, y, delay }]`: send a mouseMove to (x, y) after waiting
 * `delay` ms since the previous event. The first point is one step away from
 * `from`, the last point is exactly `to`, and the delays add up to the
 * movement duration.
 *
 * options:
 *   random   - () => [0, 1), defaults to Math.random
 *   bounds   - { width, height }: points are clamped inside the game view
 *   minMs, maxMs - duration range (defaults 100-250 ms)
 */
function buildPath(from, to, options = {}) {
    const random = options.random || Math.random
    const dx = to.x - from.x
    const dy = to.y - from.y
    const distance = Math.hypot(dx, dy)

    if (distance < STILL_DISTANCE) {
        return [{ x: to.x, y: to.y, delay: 0 }]
    }

    const steps = stepCount(distance, random)
    const duration = moveDuration(distance, random, options)

    // Unit normal of the straight line; the arc bulges to one random side.
    const nx = -dy / distance
    const ny = dx / distance
    const side = random() < 0.5 ? -1 : 1
    const bend = distance * randomBetween(random, 0.06, 0.22) * side
    // The two control points bend by slightly different amounts so the curve
    // is not perfectly symmetric.
    const bend1 = bend * randomBetween(random, 0.7, 1.3)
    const bend2 = bend * randomBetween(random, 0.7, 1.3)
    const t1 = randomBetween(random, 0.2, 0.4)
    const t2 = randomBetween(random, 0.6, 0.8)

    const c1 = {
        x: from.x + (dx * t1) + (nx * bend1),
        y: from.y + (dy * t1) + (ny * bend1)
    }
    const c2 = {
        x: from.x + (dx * t2) + (nx * bend2),
        y: from.y + (dy * t2) + (ny * bend2)
    }

    // Randomised but always positive step intervals that sum to `duration`.
    const weights = []

    for (let i = 0; i < steps; i += 1) {
        weights.push(randomBetween(random, 0.75, 1.25))
    }

    const weightSum = weights.reduce((sum, w) => sum + w, 0)
    const delays = weights.map(w => Math.round(duration * w / weightSum))
    // Put the rounding error on the last step so the total is exact.
    delays[steps - 1] += duration - delays.reduce((sum, d) => sum + d, 0)

    const maxX = options.bounds ? options.bounds.width - 1 : Infinity
    const maxY = options.bounds ? options.bounds.height - 1 : Infinity
    const points = []

    for (let i = 1; i <= steps; i += 1) {
        const t = ease(i / steps)
        const last = i === steps

        points.push({
            x: last ? to.x : Math.round(clamp(cubicBezier(from.x, c1.x, c2.x, to.x, t), 0, maxX)),
            y: last ? to.y : Math.round(clamp(cubicBezier(from.y, c1.y, c2.y, to.y, t), 0, maxY)),
            delay: Math.max(0, delays[i - 1])
        })
    }

    return points
}

/**
 * Where the pointer "comes from" when its last position is unknown (first
 * command after the plugin starts): a random point 80-220 px away.
 */
function entryPoint(to, options = {}) {
    const random = options.random || Math.random
    const angle = randomBetween(random, 0, Math.PI * 2)
    const radius = randomBetween(random, 80, 220)
    const maxX = options.bounds ? options.bounds.width - 1 : Infinity
    const maxY = options.bounds ? options.bounds.height - 1 : Infinity

    return {
        x: Math.round(clamp(to.x + (Math.cos(angle) * radius), 0, maxX)),
        y: Math.round(clamp(to.y + (Math.sin(angle) * radius), 0, maxY))
    }
}

module.exports = {
    MOVE_MIN_MS,
    MOVE_MAX_MS,
    MIN_STEPS,
    MAX_STEPS,
    STILL_DISTANCE,
    ease,
    stepCount,
    moveDuration,
    buildPath,
    entryPoint
}

// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.ui.map

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animate
import androidx.compose.animation.core.spring
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.drag
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.layout.onPlaced
import androidx.compose.ui.layout.positionInParent
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/**
 * Drag a directions stop by its handle to another place in the list.
 *
 * It moves as the workout builder's rows do (builder/BuilderReorder.kt): the
 * row lifts the moment the handle is touched, with no long press, grows a
 * little and casts a shadow, follows the finger, and the rows it passes
 * glide aside. That helper is not reused: it is built on a LazyColumn and on
 * the builder's groups, and the stops are a handful of rows in a plain
 * Column inside the sheet's own scroll.
 *
 * The new order is kept here while the finger is down and handed to the
 * view model once, on release ([onDrop]): each stop crossed would otherwise
 * ask for a route, and the map's letters would hop about under the drag.
 * Rows are keyed by where their stop was when the drag began, so a row keeps
 * its identity (and its slide) throughout.
 */
internal class StopDrag(private val scope: CoroutineScope) {
    /** The stops' original places, in the order they are now shown; null at rest. */
    var order by mutableStateOf<List<Int>?>(null)
        private set
    /** The row being dragged, or settling after a drop. */
    var dragging by mutableStateOf<Int?>(null)
        private set
    private var fingerTop by mutableFloatStateOf(0f)
    private val lift = Animatable(0f)
    private var active = false
    private var settling: Job? = null

    /** The stops the drag began on: [order] holds for them, and only them. */
    private var base: List<Any?>? = null
    /** Each row's top and height as laid out (no drag or slide offset). State,
     *  so the dragged row is redrawn the frame its layout moves. */
    private val tops = mutableStateMapOf<Int, Float>()
    private val heights = mutableMapOf<Int, Int>()
    /** A row that just changed places, drawn where it was and gliding home. */
    private val slides = mutableStateMapOf<Int, Float>()
    /** After a swap, the dragged row's top before it: no other swap until it moves. */
    private var awaiting: Float? = null
    /** Dropped and handed over, the view model's new list not yet drawn. The
     *  rows trade keys when it is, so no move of theirs is a slide till then. */
    private var handedOver = false

    var onDrop: (from: Int, to: Int) -> Unit = { _, _ -> }

    /**
     * The order to draw [stops] in. Once the drop is handed over, the view
     * model's list is a new one, in the new order, and is drawn as it is:
     * keeping [order] until then means no frame shows the old order between.
     */
    fun shown(stops: List<Any?>): List<Int> =
        order?.takeIf { stops === base && it.size == stops.size } ?: List(stops.size) { it }

    fun placed(key: Int, top: Float, height: Int) {
        val was = tops[key]
        tops[key] = top
        heights[key] = height
        if (key == dragging) {
            if (awaiting != null && top != awaiting) awaiting = null
            return
        }
        if (!handedOver && was != null && was != top) {
            // Drawn where it was, then let go towards where it is now.
            val from = (slides[key] ?: 0f) + was - top
            slides[key] = from
            scope.launch {
                animate(from, 0f, animationSpec = spring(stiffness = Spring.StiffnessMediumLow)) { v, _ -> slides[key] = v }
            }
        }
    }

    fun start(key: Int, stops: List<Any?>) {
        if (settling?.isActive == true) return
        base = stops
        handedOver = false
        order = List(stops.size) { it }
        dragging = key
        fingerTop = tops[key] ?: 0f
        awaiting = null
        active = true
        scope.launch { lift.animateTo(1f, spring(stiffness = Spring.StiffnessMediumLow)) }
    }

    fun by(dy: Float) {
        if (!active) return
        fingerTop += dy
        if (awaiting != null) return
        val o = order ?: return
        val key = dragging ?: return
        val next = stepped(o, key, fingerTop, tops, heights)
        if (next !== o) {
            awaiting = tops[key]
            order = next
        }
    }

    /** Let go: settle into the place it was dropped in, come down, then hand the order over. */
    fun end() {
        if (!active) return
        active = false
        val key = dragging ?: return
        settling = scope.launch {
            launch { lift.animateTo(0f, spring(stiffness = Spring.StiffnessMediumLow)) }
            tops[key]?.let { home ->
                animate(fingerTop, home, animationSpec = spring(stiffness = Spring.StiffnessMediumLow)) { v, _ -> fingerTop = v }
            }
            lift.animateTo(0f)
            val to = order?.indexOf(key) ?: key
            // The rows are keyed by place again once the new list arrives, so
            // the old positions say nothing about them: no slide when they do.
            tops.clear()
            slides.clear()
            dragging = null
            if (to >= 0 && to != key) {
                handedOver = true
                onDrop(key, to)
            } else {
                order = null
            }
        }
    }

    /** The view model's stops, each time they change: a dropped order is done with. */
    fun settled(stops: List<Any?>) {
        if (stops === base || dragging != null) return
        handedOver = false
        order = null
        base = null
    }

    /** The row's offset and lift, for its graphics layer. */
    fun Modifier.stopRow(key: Int, shape: Shape): Modifier = this
        .zIndex(if (key == dragging) 1f else 0f)
        .onPlaced { c -> placed(key, c.positionInParent().y, c.size.height) }
        .graphicsLayer {
            if (key == dragging) {
                val l = lift.value
                translationY = fingerTop - (tops[key] ?: fingerTop)
                val s = 1f + LIFT_SCALE * l
                scaleX = s
                scaleY = s
                shadowElevation = LIFT_ELEVATION.toPx() * l
                this.shape = shape
                clip = false
            } else {
                translationY = slides[key] ?: 0f
            }
        }

    /**
     * The handle: lifts on touch, with no slop to wait out, and consumes
     * everything so neither the sheet nor its scroll moves under the drag.
     */
    fun Modifier.handle(key: Int, stops: List<Any?>): Modifier = pointerInput(key, stops) {
        awaitEachGesture {
            val down = awaitFirstDown()
            down.consume()
            start(key, stops)
            try {
                drag(down.id) { change ->
                    by(change.positionChange().y)
                    change.consume()
                }
            } finally {
                end()
            }
        }
    }

    private companion object {
        /** As the builder's: enough to read as picked up, not to cover the neighbours. */
        const val LIFT_SCALE = 0.04f
        val LIFT_ELEVATION = 12.dp
    }
}

@Composable
internal fun rememberStopDrag(onDrop: (from: Int, to: Int) -> Unit): StopDrag {
    val scope = rememberCoroutineScope()
    val drag = remember { StopDrag(scope) }
    drag.onDrop = onDrop
    return drag
}

/**
 * One step of a drag: [order] with the row [key] moved past one neighbour,
 * once the middle of the row held at [fingerTop] is past that neighbour's
 * middle; otherwise [order] itself.
 */
internal fun stepped(
    order: List<Int>,
    key: Int,
    fingerTop: Float,
    tops: Map<Int, Float>,
    heights: Map<Int, Int>,
): List<Int> {
    val p = order.indexOf(key)
    if (p < 0) return order
    fun middle(k: Int): Float? = tops[k]?.let { it + (heights[k] ?: 0) / 2f }
    val mid = fingerTop + (heights[key] ?: 0) / 2f
    val prev = order.getOrNull(p - 1)?.let(::middle)
    val next = order.getOrNull(p + 1)?.let(::middle)
    val to = when {
        prev != null && mid < prev -> p - 1
        next != null && mid > next -> p + 1
        else -> return order
    }
    return order.toMutableList().apply { add(to, removeAt(p)) }
}

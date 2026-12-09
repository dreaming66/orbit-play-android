package dev.orbitplay.android.input

import android.content.Context
import android.graphics.*
import android.os.SystemClock
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import dev.orbitplay.android.lib.ControllerState
import kotlin.math.hypot
import kotlin.math.roundToInt

enum class TouchControlMode {
    HIDDEN,
    GAMEPAD,
    TOUCHPAD_ONLY
}

/**
 * Modern translucent DualSense overlay & Touchpad swipe/click surface.
 * Switches cleanly between HIDDEN, GAMEPAD, and TOUCHPAD_ONLY, and forwards blank-area taps
 * so floating stream toolbars collapse when empty screen space is tapped.
 */
class TouchControlsView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    var mode: TouchControlMode = TouchControlMode.HIDDEN
        set(value) {
            field = value
            resetAllTouches()
            visibility = if (value == TouchControlMode.HIDDEN) GONE else VISIBLE
            invalidate()
        }

    var onStateChanged: ((ControllerState) -> Unit)? = null
    var onBlankAreaTap: (() -> Unit)? = null
    var isTopMenuOpen: (() -> Boolean)? = null

    private val touchSlop = ViewConfiguration.get(context).scaledTouchSlop.toFloat().coerceAtLeast(18f)

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(112, 12, 18, 34)
        style = Paint.Style.FILL
    }
    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(150, 148, 163, 184)
        style = Paint.Style.STROKE
        strokeWidth = 2.5f
    }
    private val activePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(190, 37, 99, 235)
        style = Paint.Style.FILL
    }
    private val activeBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(235, 125, 211, 252)
        style = Paint.Style.STROKE
        strokeWidth = 3f
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(235, 241, 245, 249)
        textSize = 28f
        textAlign = Paint.Align.CENTER
        typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
    }
    private val activeTextPaint = Paint(textPaint).apply {
        color = Color.WHITE
    }
    private val mutedHintPaint = Paint(textPaint).apply {
        color = Color.argb(110, 226, 232, 240)
        textSize = 24f
    }

    private data class ButtonZone(
        val id: String,
        val label: String,
        val rect: RectF,
        val mask: UInt = 0U,
        val isL2: Boolean = false,
        val isR2: Boolean = false,
        val isCircle: Boolean = false,
        val accentColor: Int? = null
    )

    private val buttons = mutableListOf<ButtonZone>()
    private val pressedButtons = mutableMapOf<Int, ButtonZone>()
    private val activeZoneIds = HashSet<String>(16)

    private var leftStickCenter = PointF()
    private var rightStickCenter = PointF()
    private var stickRadius = 80f
    private var leftStickPointerId: Int? = null
    private var rightStickPointerId: Int? = null
    private var leftStickX = 0f
    private var leftStickY = 0f
    private var rightStickX = 0f
    private var rightStickY = 0f

    private var touchpadRect = RectF()
    private val pointerToTouchId = mutableMapOf<Int, UByte>()
    private val touchState = ControllerState()
    private var touchpadClicked = false

    private var blankTapPointerId: Int? = null
    private var blankTapDownX = 0f
    private var blankTapDownY = 0f
    private var blankTapDownMs = 0L

    private var tpMenuDismissPointerId: Int? = null
    private var tpMenuDismissDownX = 0f
    private var tpMenuDismissDownY = 0f
    private var tpMenuDismissDownMs = 0L

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        layoutZones(w.toFloat(), h.toFloat())
    }

    private fun layoutZones(w: Float, h: Float) {
        buttons.clear()
        if (w <= 0f || h <= 0f) return

        val pad = minOf(w, h) * 0.035f
        val btnW = minOf(w * 0.075f, 118f)
        val btnH = minOf(h * 0.095f, 82f)
        val faceSize = minOf(w, h) * 0.115f
        stickRadius = minOf(w, h) * 0.11f

        // Top shoulders L2 / L1 and R1 / R2
        buttons += ButtonZone("l2", "L2", RectF(pad, pad * 2.4f, pad + btnW, pad * 2.4f + btnH), isL2 = true)
        buttons += ButtonZone("l1", "L1", RectF(pad * 1.4f + btnW, pad * 2.4f, pad * 1.4f + btnW * 2f, pad * 2.4f + btnH), mask = ControllerState.BUTTON_L1)
        buttons += ButtonZone("r1", "R1", RectF(w - pad * 1.4f - btnW * 2f, pad * 2.4f, w - pad * 1.4f - btnW, pad * 2.4f + btnH), mask = ControllerState.BUTTON_R1)
        buttons += ButtonZone("r2", "R2", RectF(w - pad - btnW, pad * 2.4f, w - pad, pad * 2.4f + btnH), isR2 = true)

        // Center top touchpad + Create / PS / Options
        val tpW = w * 0.24f
        val tpH = h * 0.145f
        touchpadRect = RectF((w - tpW) * 0.5f, pad * 1.6f, (w + tpW) * 0.5f, pad * 1.6f + tpH)

        val sysW = btnW * 0.85f
        val sysH = btnH * 0.68f
        val sysY = h - pad - sysH
        buttons += ButtonZone("create", "CREATE", RectF(w * 0.34f - sysW * 0.5f, sysY, w * 0.34f + sysW * 0.5f, sysY + sysH), mask = ControllerState.BUTTON_SHARE)
        buttons += ButtonZone("ps", "PS", RectF(w * 0.5f - sysW * 0.5f, sysY, w * 0.5f + sysW * 0.5f, sysY + sysH), mask = ControllerState.BUTTON_PS, isCircle = true)
        buttons += ButtonZone("options", "OPT", RectF(w * 0.66f - sysW * 0.5f, sysY, w * 0.66f + sysW * 0.5f, sysY + sysH), mask = ControllerState.BUTTON_OPTIONS)

        // D-Pad left side
        val dCx = pad + faceSize * 1.55f
        val dCy = h * 0.45f
        val dS = faceSize * 0.88f
        buttons += ButtonZone("up", "▲", RectF(dCx - dS * 0.5f, dCy - dS * 1.55f, dCx + dS * 0.5f, dCy - dS * 0.55f), mask = ControllerState.BUTTON_DPAD_UP)
        buttons += ButtonZone("down", "▼", RectF(dCx - dS * 0.5f, dCy + dS * 0.55f, dCx + dS * 0.5f, dCy + dS * 1.55f), mask = ControllerState.BUTTON_DPAD_DOWN)
        buttons += ButtonZone("left", "◀", RectF(dCx - dS * 1.55f, dCy - dS * 0.5f, dCx - dS * 0.55f, dCy + dS * 0.5f), mask = ControllerState.BUTTON_DPAD_LEFT)
        buttons += ButtonZone("right", "▶", RectF(dCx + dS * 0.55f, dCy - dS * 0.5f, dCx + dS * 1.55f, dCy + dS * 0.5f), mask = ControllerState.BUTTON_DPAD_RIGHT)

        // PlayStation Circular Face Buttons right side
        val fCx = w - pad - faceSize * 1.55f
        val fCy = h * 0.45f
        buttons += ButtonZone("triangle", "△", RectF(fCx - dS * 0.5f, fCy - dS * 1.55f, fCx + dS * 0.5f, fCy - dS * 0.55f), mask = ControllerState.BUTTON_PYRAMID, isCircle = true, accentColor = Color.parseColor("#34D399"))
        buttons += ButtonZone("cross", "✕", RectF(fCx - dS * 0.5f, fCy + dS * 0.55f, fCx + dS * 0.5f, fCy + dS * 1.55f), mask = ControllerState.BUTTON_CROSS, isCircle = true, accentColor = Color.parseColor("#60A5FA"))
        buttons += ButtonZone("square", "□", RectF(fCx - dS * 1.55f, fCy - dS * 0.5f, fCx - dS * 0.55f, fCy + dS * 0.5f), mask = ControllerState.BUTTON_BOX, isCircle = true, accentColor = Color.parseColor("#E879F9"))
        buttons += ButtonZone("circle", "○", RectF(fCx + dS * 0.55f, fCy - dS * 0.5f, fCx + dS * 1.55f, fCy + dS * 0.5f), mask = ControllerState.BUTTON_MOON, isCircle = true, accentColor = Color.parseColor("#FB7185"))

        // Analog sticks
        leftStickCenter = PointF(w * 0.24f, h * 0.74f)
        rightStickCenter = PointF(w * 0.76f, h * 0.74f)

        // L3 / R3 pills above sticks
        buttons += ButtonZone("l3", "L3", RectF(leftStickCenter.x - sysW * 0.45f, leftStickCenter.y - stickRadius - sysH * 1.15f, leftStickCenter.x + sysW * 0.45f, leftStickCenter.y - stickRadius - 8f), mask = ControllerState.BUTTON_L3)
        buttons += ButtonZone("r3", "R3", RectF(rightStickCenter.x - sysW * 0.45f, rightStickCenter.y - stickRadius - sysH * 1.15f, rightStickCenter.x + sysW * 0.45f, rightStickCenter.y - stickRadius - 8f), mask = ControllerState.BUTTON_R3)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (mode == TouchControlMode.HIDDEN) return

        if (mode == TouchControlMode.TOUCHPAD_ONLY) {
            val fullRect = RectF(24f, 24f, width - 24f, height - 24f)
            canvas.drawRoundRect(fullRect, 24f, 24f, if (touchpadClicked) activePaint else bgPaint)
            canvas.drawRoundRect(fullRect, 24f, 24f, if (touchpadClicked) activeBorderPaint else borderPaint)
            canvas.drawText("TOUCHPAD", width * 0.5f, height * 0.5f, mutedHintPaint)
            return
        }

        // Touchpad box
        canvas.drawRoundRect(touchpadRect, 18f, 18f, if (touchpadClicked) activePaint else bgPaint)
        canvas.drawRoundRect(touchpadRect, 18f, 18f, if (touchpadClicked) activeBorderPaint else borderPaint)
        canvas.drawText("TOUCHPAD", touchpadRect.centerX(), touchpadRect.centerY() + 9f, mutedHintPaint)

        // Buttons
        activeZoneIds.clear()
        for (btn in pressedButtons.values) activeZoneIds.add(btn.id)

        for (btn in buttons) {
            val isPressed = btn.id in activeZoneIds
            val fill = if (isPressed) activePaint else bgPaint
            val stroke = if (isPressed) activeBorderPaint else borderPaint
            if (btn.isCircle) {
                val r = minOf(btn.rect.width(), btn.rect.height()) * 0.5f
                canvas.drawCircle(btn.rect.centerX(), btn.rect.centerY(), r, fill)
                canvas.drawCircle(btn.rect.centerX(), btn.rect.centerY(), r, stroke)
            } else {
                canvas.drawRoundRect(btn.rect, 14f, 14f, fill)
                canvas.drawRoundRect(btn.rect, 14f, 14f, stroke)
            }
            val labelPaint = if (isPressed) {
                activeTextPaint
            } else if (btn.accentColor != null) {
                textPaint.color = btn.accentColor
                textPaint
            } else {
                textPaint.color = Color.argb(235, 241, 245, 249)
                textPaint
            }
            val fm = labelPaint.fontMetrics
            val baseline = btn.rect.centerY() - (fm.ascent + fm.descent) * 0.5f
            canvas.drawText(btn.label, btn.rect.centerX(), baseline, labelPaint)
        }
        textPaint.color = Color.argb(235, 241, 245, 249)

        // Analog sticks
        drawStick(canvas, leftStickCenter, leftStickX, leftStickY, leftStickPointerId != null, "L")
        drawStick(canvas, rightStickCenter, rightStickX, rightStickY, rightStickPointerId != null, "R")
    }

    private fun drawStick(
        canvas: Canvas,
        center: PointF,
        nx: Float,
        ny: Float,
        active: Boolean,
        label: String
    ) {
        canvas.drawCircle(center.x, center.y, stickRadius, bgPaint)
        canvas.drawCircle(center.x, center.y, stickRadius, if (active) activeBorderPaint else borderPaint)
        val kx = center.x + nx * stickRadius * 0.72f
        val ky = center.y + ny * stickRadius * 0.72f
        canvas.drawCircle(kx, ky, stickRadius * 0.42f, if (active) activePaint else bgPaint)
        canvas.drawCircle(kx, ky, stickRadius * 0.42f, if (active) activeBorderPaint else borderPaint)
        val p = if (active) activeTextPaint else textPaint
        val fm = p.fontMetrics
        canvas.drawText(label, kx, ky - (fm.ascent + fm.descent) * 0.5f, p)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (mode == TouchControlMode.HIDDEN) return false

        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_POINTER_DOWN -> {
                val idx = event.actionIndex
                val pid = event.getPointerId(idx)
                val x = event.getX(idx)
                val y = event.getY(idx)

                if (mode == TouchControlMode.TOUCHPAD_ONLY) {
                    if (isTopMenuOpen?.invoke() == true) {
                        tpMenuDismissPointerId = pid
                        tpMenuDismissDownX = x
                        tpMenuDismissDownY = y
                        tpMenuDismissDownMs = SystemClock.uptimeMillis()
                        return true
                    }
                    val tx = ((x / width.coerceAtLeast(1)) * ControllerState.TOUCHPAD_WIDTH.toFloat())
                        .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_WIDTH.toInt()).toUShort()
                    val ty = ((y / height.coerceAtLeast(1)) * ControllerState.TOUCHPAD_HEIGHT.toFloat())
                        .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_HEIGHT.toInt()).toUShort()
                    touchState.startTouch(tx, ty)?.let { pointerToTouchId[pid] = it }
                    touchpadClicked = true
                    emit()
                    invalidate()
                    return true
                } else {
                    val zone = buttons.firstOrNull { it.rect.contains(x, y) }
                    if (zone != null) {
                        pressedButtons[pid] = zone
                        emit()
                        invalidate()
                        return true
                    } else if (touchpadRect.contains(x, y)) {
                        val tx = (((x - touchpadRect.left) / touchpadRect.width()) * ControllerState.TOUCHPAD_WIDTH.toFloat())
                            .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_WIDTH.toInt()).toUShort()
                        val ty = (((y - touchpadRect.top) / touchpadRect.height()) * ControllerState.TOUCHPAD_HEIGHT.toFloat())
                            .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_HEIGHT.toInt()).toUShort()
                        touchState.startTouch(tx, ty)?.let { pointerToTouchId[pid] = it }
                        touchpadClicked = true
                        emit()
                        invalidate()
                        return true
                    } else if (hypot(x - leftStickCenter.x, y - leftStickCenter.y) <= stickRadius * 1.45f) {
                        leftStickPointerId = pid
                        updateStick(true, x, y)
                        emit()
                        invalidate()
                        return true
                    } else if (hypot(x - rightStickCenter.x, y - rightStickCenter.y) <= stickRadius * 1.45f) {
                        rightStickPointerId = pid
                        updateStick(false, x, y)
                        emit()
                        invalidate()
                        return true
                    } else {
                        // Tapped blank area outside all virtual controls
                        if (blankTapPointerId == null) {
                            blankTapPointerId = pid
                            blankTapDownX = x
                            blankTapDownY = y
                            blankTapDownMs = SystemClock.uptimeMillis()
                        }
                        return true
                    }
                }
            }

            MotionEvent.ACTION_MOVE -> {
                var controlDirty = false
                for (i in 0 until event.pointerCount) {
                    val pid = event.getPointerId(i)
                    val x = event.getX(i)
                    val y = event.getY(i)
                    if (pid == blankTapPointerId &&
                        hypot(x - blankTapDownX, y - blankTapDownY) > touchSlop
                    ) {
                        blankTapPointerId = null
                    }
                    if (pid == tpMenuDismissPointerId &&
                        hypot(x - tpMenuDismissDownX, y - tpMenuDismissDownY) > touchSlop
                    ) {
                        tpMenuDismissPointerId = null
                    }
                    if (pid == leftStickPointerId) {
                        updateStick(true, x, y)
                        controlDirty = true
                    } else if (pid == rightStickPointerId) {
                        updateStick(false, x, y)
                        controlDirty = true
                    } else {
                        pointerToTouchId[pid]?.let { tid ->
                            val rect = if (mode == TouchControlMode.TOUCHPAD_ONLY) {
                                RectF(0f, 0f, width.toFloat().coerceAtLeast(1f), height.toFloat().coerceAtLeast(1f))
                            } else {
                                touchpadRect
                            }
                            val tx = (((x - rect.left) / rect.width()) * ControllerState.TOUCHPAD_WIDTH.toFloat())
                                .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_WIDTH.toInt()).toUShort()
                            val ty = (((y - rect.top) / rect.height()) * ControllerState.TOUCHPAD_HEIGHT.toFloat())
                                .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_HEIGHT.toInt()).toUShort()
                            if (touchState.setTouchPos(tid, tx, ty)) {
                                controlDirty = true
                            }
                        }
                    }
                }
                if (controlDirty) {
                    emit()
                    invalidate()
                }
                return true
            }

            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP -> {
                val idx = event.actionIndex
                val pid = event.getPointerId(idx)
                val x = event.getX(idx)
                val y = event.getY(idx)

                if (pid == blankTapPointerId) {
                    blankTapPointerId = null
                    val dt = SystemClock.uptimeMillis() - blankTapDownMs
                    if (dt < 350L && hypot(x - blankTapDownX, y - blankTapDownY) <= touchSlop) {
                        onBlankAreaTap?.invoke()
                    }
                    return true
                }
                if (pid == tpMenuDismissPointerId) {
                    tpMenuDismissPointerId = null
                    val dt = SystemClock.uptimeMillis() - tpMenuDismissDownMs
                    if (dt < 350L && hypot(x - tpMenuDismissDownX, y - tpMenuDismissDownY) <= touchSlop) {
                        onBlankAreaTap?.invoke()
                    }
                    return true
                }

                pressedButtons.remove(pid)
                if (pid == leftStickPointerId) {
                    leftStickPointerId = null
                    leftStickX = 0f
                    leftStickY = 0f
                }
                if (pid == rightStickPointerId) {
                    rightStickPointerId = null
                    rightStickX = 0f
                    rightStickY = 0f
                }
                pointerToTouchId.remove(pid)?.let { tid ->
                    touchState.stopTouch(tid)
                    if (pointerToTouchId.isEmpty()) touchpadClicked = false
                }
                emit()
                invalidate()
                return true
            }

            MotionEvent.ACTION_CANCEL -> {
                resetAllTouches()
                emit()
                invalidate()
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    private fun updateStick(left: Boolean, x: Float, y: Float) {
        val c = if (left) leftStickCenter else rightStickCenter
        val dx = (x - c.x) / stickRadius
        val dy = (y - c.y) / stickRadius
        val dist = hypot(dx, dy).coerceAtLeast(1f)
        val nx = (dx / dist).coerceIn(-1f, 1f)
        val ny = (dy / dist).coerceIn(-1f, 1f)
        if (left) {
            leftStickX = nx
            leftStickY = ny
        } else {
            rightStickX = nx
            rightStickY = ny
        }
    }

    private fun resetAllTouches() {
        pressedButtons.clear()
        leftStickPointerId = null
        rightStickPointerId = null
        blankTapPointerId = null
        tpMenuDismissPointerId = null
        leftStickX = 0f
        leftStickY = 0f
        rightStickX = 0f
        rightStickY = 0f
        pointerToTouchId.values.forEach { touchState.stopTouch(it) }
        pointerToTouchId.clear()
        touchpadClicked = false
    }

    fun currentState(): ControllerState {
        var mask = 0U
        var l2 = 0
        var r2 = 0
        for (btn in pressedButtons.values) {
            mask = mask or btn.mask
            if (btn.isL2) l2 = 255
            if (btn.isR2) r2 = 255
        }
        if (touchpadClicked && mode == TouchControlMode.GAMEPAD) {
            mask = mask or ControllerState.BUTTON_TOUCHPAD
        }
        touchState.buttons = mask
        touchState.l2State = l2.toUByte()
        touchState.r2State = r2.toUByte()
        touchState.leftX = (leftStickX * 32767f).roundToInt().coerceIn(-32767, 32767).toShort()
        touchState.leftY = (leftStickY * 32767f).roundToInt().coerceIn(-32767, 32767).toShort()
        touchState.rightX = (rightStickX * 32767f).roundToInt().coerceIn(-32767, 32767).toShort()
        touchState.rightY = (rightStickY * 32767f).roundToInt().coerceIn(-32767, 32767).toShort()
        return touchState
    }

    private fun emit() {
        onStateChanged?.invoke(currentState())
    }
}

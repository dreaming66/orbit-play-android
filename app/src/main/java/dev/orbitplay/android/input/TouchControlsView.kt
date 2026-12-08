package dev.orbitplay.android.input

import android.content.Context
import android.graphics.*
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import dev.orbitplay.android.lib.ControllerState
import kotlin.math.hypot
import kotlin.math.roundToInt

enum class TouchControlMode {
    HIDDEN,
    GAMEPAD,
    TOUCHPAD_ONLY
}

/**
 * Bit Press styled virtual DualSense overlay & Touchpad swipe/click surface.
 * Can switch cleanly between HIDDEN, GAMEPAD (full virtual controller), and TOUCHPAD_ONLY.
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

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(145, 0x35, 0x23, 0x34)
        style = Paint.Style.FILL
    }
    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(210, 0xF4, 0xEB, 0xD4)
        style = Paint.Style.STROKE
        strokeWidth = 3f
    }
    private val activePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(190, 0xF0, 0xEF, 0x64)
        style = Paint.Style.FILL
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#F4EBD4")
        textSize = 28f
        textAlign = Paint.Align.CENTER
        typeface = Typeface.MONOSPACE
    }
    private val darkTextPaint = Paint(textPaint).apply {
        color = Color.parseColor("#352334")
    }

    private data class ButtonZone(
        val id: String,
        val label: String,
        val rect: RectF,
        val mask: UInt = 0U,
        val isL2: Boolean = false,
        val isR2: Boolean = false
    )

    private val buttons = mutableListOf<ButtonZone>()
    private val pressedButtons = mutableMapOf<Int, ButtonZone>()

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

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        layoutZones(w.toFloat(), h.toFloat())
    }

    private fun layoutZones(w: Float, h: Float) {
        buttons.clear()
        if (w <= 0f || h <= 0f) return

        val pad = minOf(w, h) * 0.035f
        val btnW = minOf(w * 0.075f, 118f)
        val btnH = minOf(h * 0.10f, 84f)
        val faceSize = minOf(w, h) * 0.115f
        stickRadius = minOf(w, h) * 0.11f

        // Top shoulders L2 / L1 and R1 / R2
        buttons += ButtonZone("l2", "L2", RectF(pad, pad * 2.2f, pad + btnW, pad * 2.2f + btnH), isL2 = true)
        buttons += ButtonZone("l1", "L1", RectF(pad * 1.4f + btnW, pad * 2.2f, pad * 1.4f + btnW * 2f, pad * 2.2f + btnH), mask = ControllerState.BUTTON_L1)
        buttons += ButtonZone("r1", "R1", RectF(w - pad * 1.4f - btnW * 2f, pad * 2.2f, w - pad * 1.4f - btnW, pad * 2.2f + btnH), mask = ControllerState.BUTTON_R1)
        buttons += ButtonZone("r2", "R2", RectF(w - pad - btnW, pad * 2.2f, w - pad, pad * 2.2f + btnH), isR2 = true)

        // Center top touchpad + Share / PS / Options
        val tpW = w * 0.24f
        val tpH = h * 0.15f
        touchpadRect = RectF((w - tpW) * 0.5f, pad * 1.6f, (w + tpW) * 0.5f, pad * 1.6f + tpH)

        val sysW = btnW * 0.85f
        val sysH = btnH * 0.68f
        val sysY = h - pad - sysH
        buttons += ButtonZone("create", "CREATE", RectF(w * 0.32f - sysW * 0.5f, sysY, w * 0.32f + sysW * 0.5f, sysY + sysH), mask = ControllerState.BUTTON_SHARE)
        buttons += ButtonZone("ps", "PS", RectF(w * 0.5f - sysW * 0.5f, sysY, w * 0.5f + sysW * 0.5f, sysY + sysH), mask = ControllerState.BUTTON_PS)
        buttons += ButtonZone("options", "OPT", RectF(w * 0.68f - sysW * 0.5f, sysY, w * 0.68f + sysW * 0.5f, sysY + sysH), mask = ControllerState.BUTTON_OPTIONS)

        // D-Pad left side
        val dCx = pad + faceSize * 1.55f
        val dCy = h * 0.44f
        val dS = faceSize * 0.88f
        buttons += ButtonZone("up", "▲", RectF(dCx - dS * 0.5f, dCy - dS * 1.55f, dCx + dS * 0.5f, dCy - dS * 0.55f), mask = ControllerState.BUTTON_DPAD_UP)
        buttons += ButtonZone("down", "▼", RectF(dCx - dS * 0.5f, dCy + dS * 0.55f, dCx + dS * 0.5f, dCy + dS * 1.55f), mask = ControllerState.BUTTON_DPAD_DOWN)
        buttons += ButtonZone("left", "◀", RectF(dCx - dS * 1.55f, dCy - dS * 0.5f, dCx - dS * 0.55f, dCy + dS * 0.5f), mask = ControllerState.BUTTON_DPAD_LEFT)
        buttons += ButtonZone("right", "▶", RectF(dCx + dS * 0.55f, dCy - dS * 0.5f, dCx + dS * 1.55f, dCy + dS * 0.5f), mask = ControllerState.BUTTON_DPAD_RIGHT)

        // Face buttons right side
        val fCx = w - pad - faceSize * 1.55f
        val fCy = h * 0.44f
        buttons += ButtonZone("triangle", "△", RectF(fCx - dS * 0.5f, fCy - dS * 1.55f, fCx + dS * 0.5f, fCy - dS * 0.55f), mask = ControllerState.BUTTON_PYRAMID)
        buttons += ButtonZone("cross", "✕", RectF(fCx - dS * 0.5f, fCy + dS * 0.55f, fCx + dS * 0.5f, fCy + dS * 1.55f), mask = ControllerState.BUTTON_CROSS)
        buttons += ButtonZone("square", "□", RectF(fCx - dS * 1.55f, fCy - dS * 0.5f, fCx - dS * 0.55f, fCy + dS * 0.5f), mask = ControllerState.BUTTON_BOX)
        buttons += ButtonZone("circle", "○", RectF(fCx + dS * 0.55f, fCy - dS * 0.5f, fCx + dS * 1.55f, fCy + dS * 0.5f), mask = ControllerState.BUTTON_MOON)

        // Sticks
        leftStickCenter = PointF(w * 0.24f, h * 0.74f)
        rightStickCenter = PointF(w * 0.76f, h * 0.74f)

        // L3 / R3 pills near sticks
        buttons += ButtonZone("l3", "L3", RectF(leftStickCenter.x - sysW * 0.45f, leftStickCenter.y - stickRadius - sysH * 1.15f, leftStickCenter.x + sysW * 0.45f, leftStickCenter.y - stickRadius - 8f), mask = ControllerState.BUTTON_L3)
        buttons += ButtonZone("r3", "R3", RectF(rightStickCenter.x - sysW * 0.45f, rightStickCenter.y - stickRadius - sysH * 1.15f, rightStickCenter.x + sysW * 0.45f, rightStickCenter.y - stickRadius - 8f), mask = ControllerState.BUTTON_R3)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (mode == TouchControlMode.HIDDEN) return

        if (mode == TouchControlMode.TOUCHPAD_ONLY) {
            val fullRect = RectF(24f, 24f, width - 24f, height - 24f)
            canvas.drawRoundRect(fullRect, 18f, 18f, if (touchpadClicked) activePaint else bgPaint)
            canvas.drawRoundRect(fullRect, 18f, 18f, borderPaint)
            canvas.drawText("TOUCHPAD", width * 0.5f, height * 0.5f, textPaint)
            return
        }

        // Touchpad box
        canvas.drawRoundRect(touchpadRect, 12f, 12f, if (touchpadClicked) activePaint else bgPaint)
        canvas.drawRoundRect(touchpadRect, 12f, 12f, borderPaint)
        canvas.drawText("PAD", touchpadRect.centerX(), touchpadRect.centerY() + 10f, textPaint)

        // Buttons
        val activeIds = pressedButtons.values.map { it.id }.toSet()
        for (btn in buttons) {
            val isPressed = btn.id in activeIds
            canvas.drawRoundRect(btn.rect, 10f, 10f, if (isPressed) activePaint else bgPaint)
            canvas.drawRoundRect(btn.rect, 10f, 10f, borderPaint)
            canvas.drawText(
                btn.label,
                btn.rect.centerX(),
                btn.rect.centerY() + 9f,
                if (isPressed) darkTextPaint else textPaint
            )
        }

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
        canvas.drawCircle(center.x, center.y, stickRadius, borderPaint)
        val kx = center.x + nx * stickRadius * 0.72f
        val ky = center.y + ny * stickRadius * 0.72f
        canvas.drawCircle(kx, ky, stickRadius * 0.42f, if (active) activePaint else borderPaint)
        canvas.drawText(label, kx, ky + 9f, if (active) darkTextPaint else textPaint)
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
                    val tx = ((x / width.coerceAtLeast(1)) * ControllerState.TOUCHPAD_WIDTH.toFloat())
                        .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_WIDTH.toInt()).toUShort()
                    val ty = ((y / height.coerceAtLeast(1)) * ControllerState.TOUCHPAD_HEIGHT.toFloat())
                        .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_HEIGHT.toInt()).toUShort()
                    touchState.startTouch(tx, ty)?.let { pointerToTouchId[pid] = it }
                    touchpadClicked = true
                } else {
                    val zone = buttons.firstOrNull { it.rect.contains(x, y) }
                    if (zone != null) {
                        pressedButtons[pid] = zone
                    } else if (touchpadRect.contains(x, y)) {
                        val tx = (((x - touchpadRect.left) / touchpadRect.width()) * ControllerState.TOUCHPAD_WIDTH.toFloat())
                            .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_WIDTH.toInt()).toUShort()
                        val ty = (((y - touchpadRect.top) / touchpadRect.height()) * ControllerState.TOUCHPAD_HEIGHT.toFloat())
                            .roundToInt().coerceIn(0, ControllerState.TOUCHPAD_HEIGHT.toInt()).toUShort()
                        touchState.startTouch(tx, ty)?.let { pointerToTouchId[pid] = it }
                        touchpadClicked = true
                    } else if (hypot(x - leftStickCenter.x, y - leftStickCenter.y) <= stickRadius * 1.45f) {
                        leftStickPointerId = pid
                        updateStick(true, x, y)
                    } else if (hypot(x - rightStickCenter.x, y - rightStickCenter.y) <= stickRadius * 1.45f) {
                        rightStickPointerId = pid
                        updateStick(false, x, y)
                    }
                }
                emit()
                invalidate()
                return true
            }

            MotionEvent.ACTION_MOVE -> {
                for (i in 0 until event.pointerCount) {
                    val pid = event.getPointerId(i)
                    val x = event.getX(i)
                    val y = event.getY(i)
                    if (pid == leftStickPointerId) {
                        updateStick(true, x, y)
                    } else if (pid == rightStickPointerId) {
                        updateStick(false, x, y)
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
                            touchState.setTouchPos(tid, tx, ty)
                        }
                    }
                }
                emit()
                invalidate()
                return true
            }

            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP -> {
                val idx = event.actionIndex
                val pid = event.getPointerId(idx)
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
        return ControllerState(
            buttons = mask,
            l2State = l2.toUByte(),
            r2State = r2.toUByte(),
            leftX = (leftStickX * 32767f).roundToInt().coerceIn(-32767, 32767).toShort(),
            leftY = (leftStickY * 32767f).roundToInt().coerceIn(-32767, 32767).toShort(),
            rightX = (rightStickX * 32767f).roundToInt().coerceIn(-32767, 32767).toShort(),
            rightY = (rightStickY * 32767f).roundToInt().coerceIn(-32767, 32767).toShort(),
            touches = touchState.touches.map { it.copy() }.toTypedArray()
        )
    }

    private fun emit() {
        onStateChanged?.invoke(currentState())
    }
}

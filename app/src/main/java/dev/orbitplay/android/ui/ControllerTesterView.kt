package dev.orbitplay.android.ui

import android.content.Context
import android.graphics.*
import android.util.AttributeSet
import android.view.View
import dev.orbitplay.android.input.ControllerSnapshot

/**
 * Live Bit Press visual tester for Bluetooth / USB controllers:
 * renders analog sticks, L2/R2 trigger bars, D-pad, face buttons, shoulders, L3/R3, Options/Create/PS/Touchpad/Mic.
 */
class ControllerTesterView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    var snapshot: ControllerSnapshot = ControllerSnapshot()
        set(value) {
            field = value
            invalidate()
        }

    private val panelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = UiHelper.CARD
        style = Paint.Style.FILL
    }
    private val linePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = UiHelper.LINE
        style = Paint.Style.STROKE
        strokeWidth = 3f
    }
    private val creamPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = UiHelper.CREAM
        style = Paint.Style.STROKE
        strokeWidth = 3f
    }
    private val activePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = UiHelper.YELLOW
        style = Paint.Style.FILL
    }
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = UiHelper.CREAM
        textSize = 26f
        textAlign = Paint.Align.CENTER
        typeface = UiHelper.font(context)
    }
    private val darkLabelPaint = Paint(labelPaint).apply {
        color = Color.WHITE
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val w = MeasureSpec.getSize(widthMeasureSpec).coerceAtLeast(480)
        val h = UiHelper.dp(context, 195)
        setMeasuredDimension(w, resolveSize(h, heightMeasureSpec))
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return

        canvas.drawRoundRect(RectF(2f, 2f, w - 2f, h - 2f), 12f, 12f, panelPaint)
        canvas.drawRoundRect(RectF(2f, 2f, w - 2f, h - 2f), 12f, 12f, linePaint)

        val slots = snapshot.pressedSlots

        // Triggers L2 / R2 bars at top corners
        drawTriggerBar(canvas, RectF(20f, 14f, w * 0.24f, 38f), snapshot.l2, "L2", "left_trigger" in slots)
        drawTriggerBar(canvas, RectF(w * 0.76f, 14f, w - 20f, 38f), snapshot.r2, "R2", "right_trigger" in slots)

        // Shoulders L1 / R1
        drawPill(canvas, RectF(20f, 46f, w * 0.24f, 74f), "L1", "left_shoulder" in slots)
        drawPill(canvas, RectF(w * 0.76f, 46f, w - 20f, 74f), "R1", "right_shoulder" in slots)

        // Center sys buttons: Create / Touchpad / Options / PS / Mic
        val cW = w * 0.105f
        val cx = w * 0.5f
        drawPill(canvas, RectF(cx - cW * 1.85f, 16f, cx - cW * 0.95f, 44f), "BACK", "back" in slots)
        drawPill(canvas, RectF(cx - cW * 0.85f, 16f, cx + cW * 0.85f, 44f), "PAD", "touchpad" in slots)
        drawPill(canvas, RectF(cx + cW * 0.95f, 16f, cx + cW * 1.85f, 44f), "OPT", "start" in slots)
        drawPill(canvas, RectF(cx - cW * 1.0f, 52f, cx - 4f, 80f), "HOME", "guide" in slots)
        drawPill(canvas, RectF(cx + 4f, 52f, cx + cW * 1.0f, 80f), "MIC", "misc1" in slots)

        // D-pad on left
        val dCx = w * 0.14f
        val dCy = h * 0.65f
        val bs = minOf(w, h) * 0.135f
        drawPill(canvas, RectF(dCx - bs * 0.5f, dCy - bs * 1.55f, dCx + bs * 0.5f, dCy - bs * 0.55f), "U", "dpad_up" in slots)
        drawPill(canvas, RectF(dCx - bs * 0.5f, dCy + bs * 0.55f, dCx + bs * 0.5f, dCy + bs * 1.55f), "D", "dpad_down" in slots)
        drawPill(canvas, RectF(dCx - bs * 1.55f, dCy - bs * 0.5f, dCx - bs * 0.55f, dCy + bs * 0.5f), "L", "dpad_left" in slots)
        drawPill(canvas, RectF(dCx + bs * 0.55f, dCy - bs * 0.5f, dCx + bs * 1.55f, dCy + bs * 0.5f), "R", "dpad_right" in slots)

        // Face buttons on right
        val fCx = w * 0.86f
        val fCy = h * 0.65f
        drawPill(canvas, RectF(fCx - bs * 0.5f, fCy - bs * 1.55f, fCx + bs * 0.5f, fCy - bs * 0.55f), "N", "north" in slots)
        drawPill(canvas, RectF(fCx - bs * 0.5f, fCy + bs * 0.55f, fCx + bs * 0.5f, fCy + bs * 1.55f), "S", "south" in slots)
        drawPill(canvas, RectF(fCx - bs * 1.55f, fCy - bs * 0.5f, fCx - bs * 0.55f, fCy + bs * 0.5f), "W", "west" in slots)
        drawPill(canvas, RectF(fCx + bs * 0.55f, fCy - bs * 0.5f, fCx + bs * 1.55f, fCy + bs * 0.5f), "E", "east" in slots)

        // Sticks
        val sR = minOf(w, h) * 0.19f
        drawStick(canvas, w * 0.37f, h * 0.70f, sR, snapshot.leftX, snapshot.leftY, "L3" to ("left_stick" in slots))
        drawStick(canvas, w * 0.63f, h * 0.70f, sR, snapshot.rightX, snapshot.rightY, "R3" to ("right_stick" in slots))
    }

    private fun drawTriggerBar(canvas: Canvas, rect: RectF, value: Float, label: String, pressed: Boolean) {
        canvas.drawRoundRect(rect, 6f, 6f, linePaint)
        val fillW = (rect.width() * value.coerceIn(0f, 1f))
        if (fillW > 2f) {
            canvas.drawRoundRect(RectF(rect.left, rect.top, rect.left + fillW, rect.bottom), 6f, 6f, activePaint)
        } else if (pressed) {
            canvas.drawRoundRect(rect, 6f, 6f, activePaint)
        }
        canvas.drawText(
            "$label ${(value * 100).toInt()}%",
            rect.centerX(),
            rect.centerY() + 8f,
            if (value > 0.5f || pressed) darkLabelPaint else labelPaint
        )
    }

    private fun drawPill(canvas: Canvas, rect: RectF, label: String, active: Boolean) {
        if (active) {
            canvas.drawRoundRect(rect, 6f, 6f, activePaint)
        } else {
            canvas.drawRoundRect(rect, 6f, 6f, linePaint)
        }
        canvas.drawText(label, rect.centerX(), rect.centerY() + 8f, if (active) darkLabelPaint else labelPaint)
    }

    private fun drawStick(
        canvas: Canvas,
        cx: Float,
        cy: Float,
        radius: Float,
        x: Float,
        y: Float,
        clickInfo: Pair<String, Boolean>
    ) {
        canvas.drawCircle(cx, cy, radius, if (clickInfo.second) creamPaint else linePaint)
        val kx = cx + x.coerceIn(-1f, 1f) * (radius * 0.72f)
        val ky = cy + y.coerceIn(-1f, 1f) * (radius * 0.72f)
        canvas.drawCircle(kx, ky, radius * 0.28f, activePaint)
        canvas.drawText(clickInfo.first, cx, cy + radius + 22f, labelPaint)
    }
}

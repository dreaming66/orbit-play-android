package dev.orbitplay.android.ui

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.text.InputType
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.*
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.ContextCompat
import dev.orbitplay.android.R
import dev.orbitplay.android.data.ThemeMode
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.service.OrbitStage

object UiHelper {
    fun stageLabel(stage: OrbitStage): String = when (stage) {
        OrbitStage.FIND -> tr("Stage: Find console")
        OrbitStage.TRUST -> tr("Stage: Enter trust code")
        OrbitStage.PAIR -> tr("Stage: Ready to pair")
        OrbitStage.READY -> tr("Stage: Ready to play")
        OrbitStage.PAIRING -> tr("Stage: Pairing…")
        OrbitStage.SETUP -> tr("Stage: Account setup")
        OrbitStage.ACTIVATION -> tr("Stage: Activation review")
        OrbitStage.RECOVERY -> tr("Stage: Recovery review")
        OrbitStage.SETUP_UNAVAILABLE -> tr("Stage: Setup unavailable")
    }

    var BG: Int = Color.parseColor("#070A11")
        private set
    var PANEL: Int = Color.parseColor("#111726")
        private set
    var CARD: Int = Color.parseColor("#161F33")
        private set
    var CREAM: Int = Color.parseColor("#F8FAFC")
        private set
    var YELLOW: Int = Color.parseColor("#38BDF8")
        private set
    var AMBER: Int = Color.parseColor("#FBBF24")
        private set
    var ACCENT: Int = Color.parseColor("#2563EB")
        private set
    var MUTED: Int = Color.parseColor("#94A3B8")
        private set
    var LINE: Int = Color.parseColor("#25334F")
        private set
    var ERROR: Int = Color.parseColor("#FB7185")
        private set
    var OK: Int = Color.parseColor("#34D399")
        private set
    var SWITCH_OFF_TRACK: Int = Color.parseColor("#334155")
        private set

    private val SANS = Typeface.create("sans-serif", Typeface.NORMAL)
    private val SANS_MEDIUM = Typeface.create("sans-serif-medium", Typeface.NORMAL)
    private val SANS_BOLD = Typeface.create("sans-serif", Typeface.BOLD)

    fun applyThemeMode(mode: ThemeMode) {
        val target = when (mode) {
            ThemeMode.SYSTEM -> AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM
            ThemeMode.LIGHT -> AppCompatDelegate.MODE_NIGHT_NO
            ThemeMode.DARK -> AppCompatDelegate.MODE_NIGHT_YES
        }
        if (AppCompatDelegate.getDefaultNightMode() != target) {
            AppCompatDelegate.setDefaultNightMode(target)
        }
    }

    fun isDarkMode(context: Context): Boolean {
        return when (AppCompatDelegate.getDefaultNightMode()) {
            AppCompatDelegate.MODE_NIGHT_YES -> true
            AppCompatDelegate.MODE_NIGHT_NO -> false
            else -> {
                val mask = context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
                mask == Configuration.UI_MODE_NIGHT_YES
            }
        }
    }

    fun syncPalette(context: Context) {
        BG = ContextCompat.getColor(context, R.color.bitpress_bg)
        PANEL = ContextCompat.getColor(context, R.color.bitpress_panel)
        CARD = ContextCompat.getColor(context, R.color.bitpress_card)
        CREAM = ContextCompat.getColor(context, R.color.bitpress_cream)
        YELLOW = ContextCompat.getColor(context, R.color.bitpress_yellow)
        AMBER = ContextCompat.getColor(context, R.color.orbit_amber)
        ACCENT = ContextCompat.getColor(context, R.color.orbit_accent_bright)
        MUTED = ContextCompat.getColor(context, R.color.bitpress_muted)
        LINE = ContextCompat.getColor(context, R.color.bitpress_line)
        ERROR = ContextCompat.getColor(context, R.color.bitpress_error)
        OK = ContextCompat.getColor(context, R.color.bitpress_ok)
        SWITCH_OFF_TRACK = ContextCompat.getColor(context, R.color.orbit_switch_track_off)
    }

    fun dp(context: Context, value: Int): Int =
        TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value.toFloat(),
            context.resources.displayMetrics
        ).toInt()

    @Suppress("UNUSED_PARAMETER")
    fun font(context: Context): Typeface = SANS

    fun mediumFont(): Typeface = SANS_MEDIUM

    fun boldFont(): Typeface = SANS_BOLD

    fun attachPressFeedback(view: View, scale: Float = 0.97f) {
        view.setOnTouchListener { v, ev ->
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN ->
                    v.animate().scaleX(scale).scaleY(scale).setDuration(90).start()
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL ->
                    v.animate().scaleX(1f).scaleY(1f).setDuration(140).start()
            }
            false
        }
    }

    fun displayText(context: Context, text: String, sizeSp: Float = 28f): TextView = TextView(context).apply {
        this.text = text
        setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp)
        setTextColor(CREAM)
        typeface = SANS_BOLD
        letterSpacing = -0.025f
    }

    fun titleText(context: Context, text: String, sizeSp: Float = 20f): TextView = TextView(context).apply {
        this.text = text
        setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp)
        setTextColor(CREAM)
        typeface = SANS_BOLD
        letterSpacing = -0.015f
    }

    fun bodyText(context: Context, text: String, muted: Boolean = false, sizeSp: Float = 15f): TextView =
        TextView(context).apply {
            this.text = text
            setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp)
            setTextColor(if (muted) MUTED else CREAM)
            typeface = SANS
        }

    fun monoText(context: Context, text: String, muted: Boolean = false, sizeSp: Float = 13f): TextView =
        TextView(context).apply {
            this.text = text
            setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp)
            setTextColor(if (muted) MUTED else CREAM)
            typeface = Typeface.MONOSPACE
        }

    fun sectionLabel(context: Context, text: String): TextView = TextView(context).apply {
        this.text = text
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
        setTextColor(CREAM)
        typeface = SANS_BOLD
        letterSpacing = -0.01f
        setPadding(dp(context, 2), dp(context, 18), 0, dp(context, 8))
    }

    fun pillBadge(
        context: Context,
        text: String,
        fgColor: Int = CREAM,
        bgColor: Int = CARD,
        strokeColor: Int = LINE
    ): TextView = TextView(context).apply {
        this.text = text
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
        setTextColor(fgColor)
        typeface = SANS_MEDIUM
        maxLines = 1
        ellipsize = TextUtils.TruncateAt.END
        background = GradientDrawable().apply {
            cornerRadius = dp(context, 999).toFloat()
            setColor(bgColor)
            setStroke(dp(context, 1), strokeColor)
        }
        setPadding(dp(context, 12), dp(context, 5), dp(context, 12), dp(context, 5))
    }

    fun updatePillBadge(
        view: TextView,
        text: String,
        fgColor: Int,
        bgColor: Int,
        strokeColor: Int
    ) {
        view.text = text
        view.setTextColor(fgColor)
        (view.background as? GradientDrawable)?.apply {
            setColor(bgColor)
            setStroke(dp(view.context, 1), strokeColor)
        }
    }

    fun panelContainer(context: Context): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_panel)
        val p = dp(context, 18)
        setPadding(p, p, p, p)
    }

    fun heroCardContainer(context: Context): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        background = ContextCompat.getDrawable(context, R.drawable.orbit_hero_card)
        val p = dp(context, 20)
        setPadding(p, p, p, p)
    }

    fun cardContainer(context: Context): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_panel)
        val p = dp(context, 16)
        setPadding(p, p, p, p)
    }

    fun primaryButton(context: Context, text: String, onClick: () -> Unit): Button = Button(context).apply {
        this.text = text
        isAllCaps = false
        setTextColor(Color.WHITE)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 16.5f)
        typeface = SANS_BOLD
        stateListAnimator = null
        elevation = 0f
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_btn_primary)
        val h = dp(context, 20)
        val v = dp(context, 13)
        setPadding(h, v, h, v)
        isFocusable = true
        attachPressFeedback(this, 0.975f)
        setOnClickListener { onClick() }
    }

    fun secondaryButton(context: Context, text: String, onClick: () -> Unit): Button = Button(context).apply {
        this.text = text
        isAllCaps = false
        setTextColor(CREAM)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f)
        typeface = SANS_MEDIUM
        stateListAnimator = null
        elevation = 0f
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_btn_secondary)
        val h = dp(context, 16)
        val v = dp(context, 11)
        setPadding(h, v, h, v)
        isFocusable = true
        attachPressFeedback(this, 0.975f)
        setOnClickListener { onClick() }
    }

    fun inputField(
        context: Context,
        hint: String,
        initial: String = "",
        inputType: Int = InputType.TYPE_CLASS_TEXT
    ): EditText = EditText(context).apply {
        setText(initial)
        this.hint = hint
        this.inputType = inputType
        setTextColor(CREAM)
        setHintTextColor(MUTED)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
        typeface = SANS
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_input)
        val h = dp(context, 14)
        val v = dp(context, 12)
        setPadding(h, v, h, v)
        layoutParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        )
    }

    fun switchRow(
        context: Context,
        label: String,
        subtitle: String? = null,
        checked: Boolean,
        onChanged: (Boolean) -> Unit
    ): Pair<LinearLayout, Switch> {
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            val v = dp(context, 10)
            setPadding(0, v, 0, v)
        }
        val textCol = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = dp(context, 14)
            }
        }
        textCol.addView(bodyText(context, label, muted = false, sizeSp = 15.5f).apply {
            typeface = SANS_MEDIUM
        })
        if (!subtitle.isNullOrBlank()) {
            textCol.addView(bodyText(context, subtitle, muted = true, sizeSp = 12.5f).apply {
                setPadding(0, dp(context, 3), 0, 0)
            })
        }
        val states = arrayOf(
            intArrayOf(android.R.attr.state_checked),
            intArrayOf()
        )
        val sw = Switch(context).apply {
            isChecked = checked
            thumbTintList = ColorStateList(states, intArrayOf(Color.WHITE, Color.WHITE))
            trackTintList = ColorStateList(states, intArrayOf(ACCENT, SWITCH_OFF_TRACK))
            setOnCheckedChangeListener { _, isChecked -> onChanged(isChecked) }
        }
        row.setOnClickListener { sw.toggle() }
        row.addView(textCol)
        row.addView(sw)
        return row to sw
    }

    fun divider(context: Context): View = View(context).apply {
        setBackgroundColor(LINE)
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(context, 1)).apply {
            topMargin = dp(context, 4)
            bottomMargin = dp(context, 4)
        }
    }

    /**
     * Segmented pill/chip selector with bold readable typography and instant state updates.
     */
    fun <T> segmentedSelector(
        context: Context,
        label: String,
        items: List<T>,
        selected: T,
        labelOf: (T) -> String,
        onSelected: (T) -> Unit
    ): LinearLayout {
        val wrapper = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            val v = dp(context, 8)
            setPadding(0, v, 0, v)
        }
        wrapper.addView(bodyText(context, label, muted = false, sizeSp = 14.5f).apply {
            typeface = SANS_MEDIUM
            setPadding(0, 0, 0, dp(context, 8))
        })

        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        var current = selected
        val chips = mutableListOf<Pair<T, TextView>>()

        fun refreshChips() {
            for ((item, tv) in chips) {
                val active = item == current
                tv.background = ContextCompat.getDrawable(
                    context,
                    if (active) R.drawable.orbit_chip_selected else R.drawable.orbit_chip_unselected
                )
                tv.setTextColor(if (active) Color.WHITE else CREAM)
                tv.typeface = if (active) SANS_BOLD else SANS_MEDIUM
            }
        }

        items.forEachIndexed { idx, item ->
            val chip = TextView(context).apply {
                text = labelOf(item)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
                gravity = Gravity.CENTER
                maxLines = 1
                minHeight = dp(context, 44)
                ellipsize = TextUtils.TruncateAt.END
                val h = dp(context, 8)
                val v = dp(context, 10)
                setPadding(h, v, h, v)
                isClickable = true
                isFocusable = true
                attachPressFeedback(this, 0.96f)
                setOnClickListener {
                    if (current != item) {
                        current = item
                        refreshChips()
                        onSelected(item)
                    }
                }
            }
            chips += item to chip
            row.addView(
                chip,
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                    if (idx < items.lastIndex) marginEnd = dp(context, 8)
                }
            )
        }
        refreshChips()
        wrapper.addView(row)
        return wrapper
    }

    fun <T> optionSpinner(
        context: Context,
        label: String,
        items: List<T>,
        selectedIndex: Int,
        labelOf: (T) -> String,
        onSelected: (Int, T) -> Unit
    ): LinearLayout {
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            val v = dp(context, 8)
            setPadding(0, v, 0, v)
        }
        val tv = bodyText(context, label, muted = false, sizeSp = 15f).apply {
            typeface = SANS_MEDIUM
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = dp(context, 10)
            }
        }
        val safeIdx = selectedIndex.coerceIn(0, (items.size - 1).coerceAtLeast(0))
        val spinner = Spinner(context).apply {
            background = ContextCompat.getDrawable(context, R.drawable.bitpress_btn_secondary)
            val adapter = object : ArrayAdapter<String>(
                context,
                android.R.layout.simple_spinner_item,
                items.map(labelOf)
            ) {
                override fun getView(position: Int, convertView: View?, parent: ViewGroup): View {
                    val v = super.getView(position, convertView, parent) as TextView
                    v.setTextColor(CREAM)
                    v.typeface = SANS_MEDIUM
                    v.textSize = 14f
                    v.setPadding(dp(context, 12), dp(context, 8), dp(context, 12), dp(context, 8))
                    return v
                }

                override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View {
                    val v = super.getDropDownView(position, convertView, parent) as TextView
                    v.setBackgroundColor(PANEL)
                    v.setTextColor(if (position == selectedItemPosition) YELLOW else CREAM)
                    v.typeface = SANS_MEDIUM
                    v.textSize = 15f
                    val p = dp(context, 14)
                    v.setPadding(p, p, p, p)
                    return v
                }
            }
            this.adapter = adapter
            setSelection(safeIdx, false)
            var lastSelected = safeIdx
            onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                    if (pos == lastSelected) return
                    lastSelected = pos
                    if (pos in items.indices) onSelected(pos, items[pos])
                }

                override fun onNothingSelected(p: AdapterView<*>?) {}
            }
        }
        row.addView(tv)
        row.addView(spinner)
        return row
    }

    fun showDialog(
        context: Context,
        title: String,
        content: View,
        closeLabel: String = tr("Close"),
        onClose: (() -> Unit)? = null
    ): AlertDialog {
        val root = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            background = ContextCompat.getDrawable(context, R.drawable.bitpress_panel)
            val p = dp(context, 18)
            setPadding(p, p, p, p)
        }
        val header = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(context, 12))
        }
        header.addView(titleText(context, title, 20f).apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        root.addView(header)

        val sep = View(context).apply {
            setBackgroundColor(LINE)
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(context, 1)).apply {
                bottomMargin = dp(context, 10)
            }
        }
        root.addView(sep)

        val scroll = ScrollView(context).apply {
            isFillViewport = false
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
            addView(content)
        }
        root.addView(scroll)

        val dialog = AlertDialog.Builder(context)
            .setView(root)
            .create()

        val closeBtn = secondaryButton(context, closeLabel) {
            onClose?.invoke()
            dialog.dismiss()
        }.apply {
            setPadding(dp(context, 14), dp(context, 7), dp(context, 14), dp(context, 7))
        }
        header.addView(closeBtn)

        dialog.window?.setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
        dialog.show()
        dialog.window?.let { w ->
            val maxW = (context.resources.displayMetrics.widthPixels * 0.92).toInt()
            w.setLayout(maxW, ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        return dialog
    }

    fun space(context: Context, heightDp: Int): View = View(context).apply {
        layoutParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            dp(context, heightDp)
        )
    }

    fun toast(context: Context, msg: String) {
        Toast.makeText(context, msg, Toast.LENGTH_SHORT).show()
    }
}

package dev.orbitplay.android.ui

import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.graphics.Typeface
import android.os.Build
import android.text.InputType
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.*
import androidx.core.content.ContextCompat
import androidx.core.content.res.ResourcesCompat
import dev.orbitplay.android.R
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
    val BG = Color.parseColor("#352334")
    val PANEL = Color.parseColor("#432E42")
    val CARD = Color.parseColor("#2A1A29")
    val CREAM = Color.parseColor("#F4EBD4")
    val YELLOW = Color.parseColor("#F0EF64")
    val MUTED = Color.parseColor("#D1BECD")
    val LINE = Color.parseColor("#776275")
    val ERROR = Color.parseColor("#FFB49A")
    val OK = Color.parseColor("#B7F4A5")

    fun dp(context: Context, value: Int): Int =
        TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value.toFloat(),
            context.resources.displayMetrics
        ).toInt()

    fun font(context: Context): Typeface? = try {
        ResourcesCompat.getFont(context, R.font.pixelify_sans)
    } catch (_: Exception) {
        Typeface.MONOSPACE
    }

    fun titleText(context: Context, text: String, sizeSp: Float = 20f): TextView = TextView(context).apply {
        this.text = text
        setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp)
        setTextColor(CREAM)
        typeface = font(context)
    }

    fun bodyText(context: Context, text: String, muted: Boolean = false, sizeSp: Float = 14f): TextView =
        TextView(context).apply {
            this.text = text
            setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp)
            setTextColor(if (muted) MUTED else CREAM)
            typeface = font(context)
        }

    fun sectionLabel(context: Context, text: String): TextView = TextView(context).apply {
        this.text = text
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
        setTextColor(YELLOW)
        typeface = font(context)
        setPadding(0, dp(context, 10), 0, dp(context, 4))
    }

    fun panelContainer(context: Context): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_panel)
        val p = dp(context, 14)
        setPadding(p, p, p, p)
    }

    fun cardContainer(context: Context): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_card)
        val p = dp(context, 12)
        setPadding(p, p, p, p)
    }

    fun primaryButton(context: Context, text: String, onClick: () -> Unit): Button = Button(context).apply {
        this.text = text
        isAllCaps = false
        setTextColor(BG)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
        typeface = font(context)
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_btn_primary)
        val h = dp(context, 16)
        val v = dp(context, 10)
        setPadding(h, v, h, v)
        isFocusable = true
        setOnClickListener { onClick() }
    }

    fun secondaryButton(context: Context, text: String, onClick: () -> Unit): Button = Button(context).apply {
        this.text = text
        isAllCaps = false
        setTextColor(CREAM)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
        typeface = font(context)
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_btn_secondary)
        val h = dp(context, 14)
        val v = dp(context, 9)
        setPadding(h, v, h, v)
        isFocusable = true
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
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
        typeface = font(context)
        background = ContextCompat.getDrawable(context, R.drawable.bitpress_input)
        val h = dp(context, 12)
        val v = dp(context, 10)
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
            val v = dp(context, 6)
            setPadding(0, v, 0, v)
        }
        val textCol = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        textCol.addView(bodyText(context, label, muted = false, sizeSp = 14f))
        if (!subtitle.isNullOrBlank()) {
            textCol.addView(bodyText(context, subtitle, muted = true, sizeSp = 12f))
        }
        val sw = Switch(context).apply {
            isChecked = checked
            setOnCheckedChangeListener { _, isChecked -> onChanged(isChecked) }
        }
        row.addView(textCol)
        row.addView(sw)
        return row to sw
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
            val v = dp(context, 5)
            setPadding(0, v, 0, v)
        }
        val tv = bodyText(context, label, muted = false, sizeSp = 14f).apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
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
                    v.typeface = font(context)
                    v.textSize = 13f
                    return v
                }

                override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View {
                    val v = super.getDropDownView(position, convertView, parent) as TextView
                    v.setBackgroundColor(PANEL)
                    v.setTextColor(if (position == selectedItemPosition) YELLOW else CREAM)
                    v.typeface = font(context)
                    v.textSize = 14f
                    val p = dp(context, 12)
                    v.setPadding(p, p, p, p)
                    return v
                }
            }
            this.adapter = adapter
            setSelection(selectedIndex.coerceIn(0, (items.size - 1).coerceAtLeast(0)), false)
            var first = true
            onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                    if (first) {
                        first = false
                        return
                    }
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
            val p = dp(context, 16)
            setPadding(p, p, p, p)
        }
        val header = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(context, 10))
        }
        header.addView(titleText(context, title, 18f).apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        root.addView(header)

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
        }
        header.addView(closeBtn)

        dialog.window?.setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
        dialog.show()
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

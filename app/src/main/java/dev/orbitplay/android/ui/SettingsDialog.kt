package dev.orbitplay.android.ui

import android.content.Context
import android.widget.LinearLayout
import dev.orbitplay.android.data.PlaybackSettings
import dev.orbitplay.android.i18n.OrbitI18n
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.service.OrbitService

object SettingsDialog {
    fun show(
        context: Context,
        service: OrbitService,
        onLanguageChanged: () -> Unit
    ) {
        val state = service.uiState.value
        val box = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }

        box.addView(UiHelper.sectionLabel(context, tr("Language")))
        val langs = OrbitI18n.LANGUAGES
        val curIdx = langs.indexOfFirst { it.code == state.languageCode }.coerceAtLeast(0)
        box.addView(
            UiHelper.optionSpinner(
                context,
                tr("Display language"),
                langs,
                curIdx,
                labelOf = { it.displayName }
            ) { _, chosen ->
                service.setLanguage(chosen.code)
                onLanguageChanged()
                UiHelper.toast(context, chosen.displayName)
            }
        )

        box.addView(UiHelper.space(context, 10))
        box.addView(UiHelper.sectionLabel(context, tr("Updates")))
        val (updRow, _) = UiHelper.switchRow(
            context,
            tr("Check for updates"),
            tr("Look for newer Orbit Play releases automatically"),
            state.updateCheckEnabled
        ) { enabled ->
            service.setUpdateCheckEnabled(enabled)
        }
        box.addView(updRow)

        val updateNote = state.availableUpdateVersion
        if (!updateNote.isNullOrBlank()) {
            box.addView(UiHelper.space(context, 8))
            box.addView(
                UiHelper.bodyText(
                    context,
                    "${tr("Update available")}: v$updateNote",
                    muted = false
                ).apply { setTextColor(UiHelper.YELLOW) }
            )
        }

        UiHelper.showDialog(context, tr("Settings"), box)
    }
}

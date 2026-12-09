package dev.orbitplay.android.ui

import android.content.Context
import android.widget.LinearLayout
import dev.orbitplay.android.data.ThemeMode
import dev.orbitplay.android.i18n.OrbitI18n
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.service.OrbitService

object SettingsDialog {
    fun buildView(
        context: Context,
        service: OrbitService,
        onThemeChanged: () -> Unit,
        onLanguageChanged: () -> Unit
    ): LinearLayout {
        val state = service.uiState.value
        val box = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }

        // ---- Appearance (Light / Dark / System) ----
        box.addView(UiHelper.sectionLabel(context, tr("Appearance")))
        val themeCard = UiHelper.cardContainer(context)
        val themes = listOf(ThemeMode.SYSTEM, ThemeMode.LIGHT, ThemeMode.DARK)
        themeCard.addView(
            UiHelper.segmentedSelector(
                context,
                tr("Theme mode"),
                themes,
                state.settings.themeMode,
                labelOf = {
                    when (it) {
                        ThemeMode.SYSTEM -> tr("Follow system")
                        ThemeMode.LIGHT -> tr("Light")
                        ThemeMode.DARK -> tr("Dark")
                    }
                }
            ) { chosen ->
                val latest = service.uiState.value.settings
                service.updateSettings(latest.copy(themeMode = chosen))
                UiHelper.applyThemeMode(chosen)
                onThemeChanged()
            }
        )
        box.addView(themeCard)

        // ---- Performance HUD ----
        box.addView(UiHelper.sectionLabel(context, tr("Performance HUD")))
        val hudCard = UiHelper.cardContainer(context)
        val (hudRow, _) = UiHelper.switchRow(
            context,
            tr("Show FPS, latency & packet loss HUD"),
            tr("Display translucent FPS, latency and packet loss in the top-left corner"),
            state.settings.showHud
        ) { enabled ->
            val latest = service.uiState.value.settings
            service.updateSettings(latest.copy(showHud = enabled))
        }
        hudCard.addView(hudRow)
        box.addView(hudCard)

        // ---- Language ----
        box.addView(UiHelper.sectionLabel(context, tr("Language")))
        val langCard = UiHelper.cardContainer(context)
        val langs = OrbitI18n.LANGUAGES
        val curIdx = langs.indexOfFirst { it.code == state.languageCode }.let { if (it >= 0) it else 0 }
        langCard.addView(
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
        box.addView(langCard)

        // ---- Updates & Helper Export ----
        box.addView(UiHelper.sectionLabel(context, tr("Updates")))
        val updCard = UiHelper.cardContainer(context)
        val (updRow, _) = UiHelper.switchRow(
            context,
            tr("Check for updates"),
            tr("Look for newer Orbit Play releases automatically"),
            state.updateCheckEnabled
        ) { enabled ->
            service.setUpdateCheckEnabled(enabled)
        }
        updCard.addView(updRow)

        val updateNote = state.availableUpdateVersion
        if (!updateNote.isNullOrBlank()) {
            updCard.addView(UiHelper.space(context, 6))
            updCard.addView(
                UiHelper.bodyText(
                    context,
                    "${tr("Update available")}: v$updateNote",
                    muted = false,
                    sizeSp = 13.5f
                ).apply { setTextColor(UiHelper.AMBER) }
            )
        }
        updCard.addView(UiHelper.space(context, 8))
        updCard.addView(
            UiHelper.secondaryButton(context, tr("Get PS5 helper (orbit-play.elf)")) {
                val file = service.exportHelperElfFile(context.cacheDir)
                ConsoleSetupDialog.shareGeneratedFile(context, file, "application/octet-stream")
            }
        )
        box.addView(updCard)

        return box
    }

    fun show(
        context: Context,
        service: OrbitService,
        onThemeChanged: () -> Unit = {},
        onLanguageChanged: () -> Unit
    ) {
        UiHelper.showDialog(
            context,
            tr("Settings"),
            buildView(context, service, onThemeChanged, onLanguageChanged)
        )
    }
}

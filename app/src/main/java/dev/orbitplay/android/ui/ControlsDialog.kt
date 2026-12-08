package dev.orbitplay.android.ui

import android.content.Context
import android.widget.LinearLayout
import android.widget.TextView
import dev.orbitplay.android.data.FaceButtonLayout
import dev.orbitplay.android.data.PlaybackSettings
import dev.orbitplay.android.data.RumbleStrength
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.input.BluetoothControllerManager
import dev.orbitplay.android.service.OrbitService
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

object ControlsDialog {
    fun show(
        context: Context,
        service: OrbitService,
        controllerManager: BluetoothControllerManager,
        scope: CoroutineScope
    ) {
        var settings = service.uiState.value.settings
        val box = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }

        val statusView = UiHelper.bodyText(context, "", muted = false)
        val detailsView = UiHelper.bodyText(context, "", muted = true, sizeSp = 12f)
        val tester = ControllerTesterView(context)

        val btnRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        btnRow.addView(
            UiHelper.secondaryButton(context, tr("Refresh")) {
                controllerManager.refreshDevices()
            }.apply {
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
        )
        btnRow.addView(UiHelper.space(context, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 8), 1)
        })
        btnRow.addView(
            UiHelper.primaryButton(context, tr("Test rumble")) {
                controllerManager.testRumble()
            }.apply {
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
        )

        box.addView(UiHelper.sectionLabel(context, tr("Connected controller")))
        box.addView(statusView)
        box.addView(detailsView)
        box.addView(UiHelper.space(context, 8))
        box.addView(btnRow)
        box.addView(UiHelper.space(context, 8))
        box.addView(tester)

        box.addView(UiHelper.space(context, 10))
        box.addView(UiHelper.sectionLabel(context, tr("Feedback & Sensors")))

        val rumbleList = RumbleStrength.entries.toList()
        box.addView(
            UiHelper.optionSpinner(
                context,
                tr("Rumble strength"),
                rumbleList,
                rumbleList.indexOf(settings.rumbleStrength),
                labelOf = {
                    when (it) {
                        RumbleStrength.OFF -> tr("Off")
                        RumbleStrength.WEAK -> tr("Weak")
                        RumbleStrength.NORMAL -> tr("Normal")
                        RumbleStrength.STRONG -> tr("Strong")
                    }
                }
            ) { _, chosen ->
                settings = settings.copy(rumbleStrength = chosen)
                service.updateSettings(settings)
                controllerManager.updateSettings(settings)
            }
        )

        val (trigRow, _) = UiHelper.switchRow(
            context,
            tr("Adaptive triggers (DualSense USB)"),
            null,
            settings.triggersEnabled
        ) { checked ->
            settings = settings.copy(triggersEnabled = checked)
            service.updateSettings(settings)
        }
        box.addView(trigRow)

        val (hapRow, _) = UiHelper.switchRow(
            context,
            tr("DualSense haptics"),
            tr("Adaptive triggers and 4ch haptics need USB-OTG; Bluetooth handles touchpad, dual rumble, gyro, and RGB lightbar."),
            settings.hapticsEnabled
        ) { checked ->
            settings = settings.copy(hapticsEnabled = checked)
            service.updateSettings(settings)
        }
        box.addView(hapRow)

        val (motRow, _) = UiHelper.switchRow(
            context,
            tr("Motion / Gyroscope"),
            tr("Controller IMU when available, or phone motion sensors"),
            settings.motionEnabled
        ) { checked ->
            settings = settings.copy(motionEnabled = checked)
            service.updateSettings(settings)
            controllerManager.updateSettings(settings)
        }
        box.addView(motRow)

        box.addView(UiHelper.space(context, 10))
        box.addView(UiHelper.sectionLabel(context, tr("Face button labels")))
        val layouts = FaceButtonLayout.entries.toList()
        box.addView(
            UiHelper.optionSpinner(
                context,
                tr("Controller layout"),
                layouts,
                layouts.indexOf(settings.faceButtonLayout),
                labelOf = {
                    when (it) {
                        FaceButtonLayout.AUTO -> tr("Auto")
                        FaceButtonLayout.PLAYSTATION -> tr("PlayStation")
                        FaceButtonLayout.XBOX -> tr("Xbox")
                        FaceButtonLayout.NINTENDO -> tr("Nintendo")
                    }
                }
            ) { _, chosen ->
                settings = settings.copy(faceButtonLayout = chosen)
                service.updateSettings(settings)
                controllerManager.updateSettings(settings)
            }
        )

        box.addView(UiHelper.space(context, 10))
        box.addView(UiHelper.sectionLabel(context, tr("Button mapping")))

        val mapContainer = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        fun rebuildMappings() {
            mapContainer.removeAllViews()
            val actions = PlaybackSettings.PAD_ACTIONS
            for ((slot, desc) in PlaybackSettings.PAD_BUTTON_ORDER) {
                val cur = settings.padMapping[slot] ?: ""
                val idx = actions.indexOf(cur).coerceAtLeast(0)
                mapContainer.addView(
                    UiHelper.optionSpinner(
                        context,
                        tr(desc),
                        actions,
                        idx,
                        labelOf = { act ->
                            when (act) {
                                "" -> tr("Unmapped")
                                "cross" -> tr("Cross (✕)")
                                "circle" -> tr("Circle (○)")
                                "square" -> tr("Square (□)")
                                "triangle" -> tr("Triangle (△)")
                                "up" -> tr("D-pad Up")
                                "down" -> tr("D-pad Down")
                                "left" -> tr("D-pad Left")
                                "right" -> tr("D-pad Right")
                                "options" -> tr("Options")
                                "create" -> tr("Create / Share")
                                "ps" -> tr("PS Button")
                                "touchpad" -> tr("Touchpad")
                                "mic" -> tr("Mic Mute")
                                else -> act.uppercase()
                            }
                        }
                    ) { _, chosen ->
                        val nextMap = settings.padMapping.toMutableMap()
                        nextMap[slot] = chosen
                        settings = settings.copy(padMapping = nextMap)
                        service.updateSettings(settings)
                        controllerManager.updateSettings(settings)
                    }
                )
            }
        }
        rebuildMappings()
        box.addView(mapContainer)

        box.addView(UiHelper.space(context, 8))
        box.addView(
            UiHelper.secondaryButton(context, tr("Reset button mapping")) {
                settings = settings.copy(padMapping = PlaybackSettings.defaultPadMapping())
                service.updateSettings(settings)
                controllerManager.updateSettings(settings)
                rebuildMappings()
                UiHelper.toast(context, tr("Reset"))
            }
        )

        val liveJob: Job = scope.launch {
            controllerManager.snapshot.collectLatest { snap ->
                tester.snapshot = snap
                val active = snap.active
                if (active == null) {
                    statusView.text = tr("No controller detected. Pair via Bluetooth or connect via USB.")
                    statusView.setTextColor(UiHelper.MUTED)
                    detailsView.text = ""
                } else {
                    statusView.text = "${active.name} (${tr(active.kind.label)})"
                    statusView.setTextColor(UiHelper.YELLOW)
                    val bat = active.batteryPercent?.let {
                        " • $it%${if (active.batteryCharging) " ⚡" else ""}"
                    } ?: ""
                    val transportLabel = tr(active.transport)
                    val imu = if (active.hasControllerImu) tr("Controller IMU") else tr("Phone IMU")
                    val rmb = if (active.hasDualRumble) tr("Dual Rumble") else if (active.hasRumble) tr("Rumble") else tr("No Rumble")
                    detailsView.text = "$transportLabel$bat • $rmb • $imu • ${tr("Detected")}: ${snap.allControllers.size}"
                }
            }
        }

        val dlg = UiHelper.showDialog(context, tr("Controls"), box) {
            liveJob.cancel()
        }
        tester.isFocusable = true
        tester.isFocusableInTouchMode = true
        tester.requestFocus()
        tester.setOnGenericMotionListener { _, ev -> controllerManager.dispatchGenericMotionEvent(ev) }
        dlg.window?.decorView?.setOnGenericMotionListener { _, ev -> controllerManager.dispatchGenericMotionEvent(ev) }
        dlg.setOnKeyListener { _, _, ev -> controllerManager.dispatchKeyEvent(ev) }
        dlg.setOnDismissListener { liveJob.cancel() }
    }
}

package dev.orbitplay.android.ui

import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.text.InputType
import android.view.View
import android.widget.*
import androidx.core.content.FileProvider
import dev.orbitplay.android.data.InstalledGame
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.lib.DiscoveryHost
import dev.orbitplay.android.lib.Target
import dev.orbitplay.android.link.OrbitLinkManager
import dev.orbitplay.android.protocol.PayloadLoader
import dev.orbitplay.android.service.OrbitService
import dev.orbitplay.android.service.OrbitStage
import dev.orbitplay.android.service.OrbitUiState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch

object ConsoleSetupDialog {

    fun buildView(
        context: Context,
        service: OrbitService,
        scope: CoroutineScope,
        activateDiscovery: Boolean = true
    ): Pair<LinearLayout, kotlinx.coroutines.Job> {
        val root = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }

        // Status & Error banner
        val statusBanner = UiHelper.cardContainer(context)
        val stageText = UiHelper.titleText(context, "", 16f)
        val msgText = UiHelper.bodyText(context, "", muted = false)
        val errText = UiHelper.bodyText(context, "", muted = false).apply {
            setTextColor(UiHelper.ERROR)
            visibility = View.GONE
        }
        val cancelBtn = UiHelper.secondaryButton(context, tr("Stop")) {
            service.stopCurrentOperation()
        }.apply { visibility = View.GONE }
        statusBanner.addView(stageText)
        statusBanner.addView(msgText)
        statusBanner.addView(errText)
        statusBanner.addView(cancelBtn)
        root.addView(statusBanner)

        // Saved Consoles Section
        root.addView(UiHelper.sectionLabel(context, tr("Saved consoles")))
        val savedConsolesBox = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        root.addView(savedConsolesBox)

        // LAN Discovery (Chiaki-ng)
        root.addView(UiHelper.sectionLabel(context, tr("Discovered on local network")))
        val discoveryStatus = UiHelper.bodyText(context, tr("Scanning local network…"), muted = true, sizeSp = 12f)
        val discoveryListBox = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        root.addView(discoveryStatus)
        root.addView(discoveryListBox)

        // Orbit Play PS5 Helper Section
        root.addView(UiHelper.sectionLabel(context, tr("PS5 Helper (Orbit Play)")))
        val hostInput = UiHelper.inputField(
            context,
            "192.168.1.50",
            service.uiState.value.host,
            InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        )
        root.addView(hostInput)
        root.addView(UiHelper.space(context, 6))

        val managerPortInput = UiHelper.inputField(
            context,
            "${tr("Payload manager port")} (${PayloadLoader.MANAGER_PORT})",
            service.uiState.value.managerPort.toString(),
            InputType.TYPE_CLASS_NUMBER
        )
        val loaderPortInput = UiHelper.inputField(
            context,
            "${tr("ELF loader port")} (${PayloadLoader.LOADER_PORT})",
            service.uiState.value.loaderPort.toString(),
            InputType.TYPE_CLASS_NUMBER
        )

        val helperBtnRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        val findBtn = UiHelper.primaryButton(context, tr("Find console")) {
            service.findConsole(hostInput.text.toString())
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        val launchBtn = UiHelper.secondaryButton(context, tr("Start helper")) {
            service.launchHelper(
                hostInput.text.toString(),
                managerPortInput.text.toString(),
                loaderPortInput.text.toString()
            )
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        helperBtnRow.addView(findBtn)
        helperBtnRow.addView(UiHelper.space(context, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 8), 1)
        })
        helperBtnRow.addView(launchBtn)
        root.addView(helperBtnRow)
        root.addView(UiHelper.space(context, 6))

        val replaceBtn = UiHelper.secondaryButton(context, tr("Update / Replace helper")) {
            service.replaceHelper(
                hostInput.text.toString(),
                managerPortInput.text.toString(),
                loaderPortInput.text.toString()
            )
        }
        root.addView(replaceBtn)

        // Dynamic Stage Controls (Trust, Pair, Setup/Recovery, Game Pick)
        val dynamicStageBox = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        root.addView(dynamicStageBox)

        // Manual Chiaki Pairing Section (PS4 & non-jailbroken PS5)
        root.addView(UiHelper.space(context, 6))
        root.addView(UiHelper.sectionLabel(context, tr("Standard pairing (PS4 / PS5 PIN)")))
        root.addView(
            UiHelper.secondaryButton(context, tr("Pair with PIN (No Helper needed)")) {
                showManualChiakiPairDialog(context, service, hostInput.text.toString())
            }
        )

        // Play Away From Home (Orbit Link)
        root.addView(UiHelper.space(context, 8))
        root.addView(UiHelper.sectionLabel(context, tr("Play away from home (Orbit Link)")))
        val linkCard = UiHelper.cardContainer(context)
        val linkStatusText = UiHelper.bodyText(context, "", muted = false)
        val linkPathText = UiHelper.bodyText(context, "", muted = true, sizeSp = 12f)
        val linkServerInput = UiHelper.inputField(
            context,
            "${tr("Orbit Link server")} (${OrbitLinkManager.PUBLIC_SERVER})",
            ""
        )
        val linkInviteInput = UiHelper.inputField(
            context,
            tr("Join code (optional for home setup)"),
            ""
        )
        val linkAwayCodeInput = UiHelper.inputField(
            context,
            tr("Away code (ABCD-EFGH)"),
            ""
        )
        val linkAwayTrustInput = UiHelper.inputField(
            context,
            tr("6-digit trust code from PS5"),
            "",
            InputType.TYPE_CLASS_NUMBER
        )

        val linkActionRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        val linkTurnOnBtn = UiHelper.primaryButton(context, tr("Turn on at home")) {
            service.linkSetup(linkServerInput.text.toString(), linkInviteInput.text.toString())
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        val linkTurnOffBtn = UiHelper.secondaryButton(context, tr("Turn off")) {
            service.linkOff()
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        linkActionRow.addView(linkTurnOnBtn)
        linkActionRow.addView(UiHelper.space(context, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 8), 1)
        })
        linkActionRow.addView(linkTurnOffBtn)

        val linkJoinAnywhereBtn = UiHelper.secondaryButton(context, tr("Set up from anywhere")) {
            service.linkJoinAnywhere(
                linkAwayCodeInput.text.toString(),
                linkAwayTrustInput.text.toString(),
                linkServerInput.text.toString()
            )
        }

        linkCard.addView(linkStatusText)
        linkCard.addView(linkPathText)
        linkCard.addView(UiHelper.space(context, 6))
        linkCard.addView(linkServerInput)
        linkCard.addView(UiHelper.space(context, 4))
        linkCard.addView(linkInviteInput)
        linkCard.addView(UiHelper.space(context, 6))
        linkCard.addView(linkActionRow)
        linkCard.addView(UiHelper.space(context, 8))
        linkCard.addView(UiHelper.bodyText(context, tr("On another phone away from home:"), muted = true, sizeSp = 12f))
        linkCard.addView(linkAwayCodeInput)
        linkCard.addView(UiHelper.space(context, 4))
        linkCard.addView(linkAwayTrustInput)
        linkCard.addView(UiHelper.space(context, 6))
        linkCard.addView(linkJoinAnywhereBtn)
        root.addView(linkCard)

        // Advanced Ports, Autostart, Power Off, Diagnostics
        root.addView(UiHelper.space(context, 8))
        root.addView(UiHelper.sectionLabel(context, tr("Advanced & Diagnostics")))
        root.addView(managerPortInput)
        root.addView(UiHelper.space(context, 4))
        root.addView(loaderPortInput)
        root.addView(UiHelper.space(context, 6))

        val autostartRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        val autostartOnBtn = UiHelper.secondaryButton(context, tr("Enable Autoload")) {
            service.setAutostart(hostInput.text.toString(), managerPortInput.text.toString(), true)
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        val autostartOffBtn = UiHelper.secondaryButton(context, tr("Disable Autoload")) {
            service.setAutostart(hostInput.text.toString(), managerPortInput.text.toString(), false)
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        autostartRow.addView(autostartOnBtn)
        autostartRow.addView(UiHelper.space(context, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 8), 1)
        })
        autostartRow.addView(autostartOffBtn)
        root.addView(autostartRow)
        root.addView(UiHelper.space(context, 6))

        val utilRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        val diagBtn = UiHelper.secondaryButton(context, tr("Export diagnostics")) {
            shareGeneratedFile(context, service.exportDiagnosticsFile(context.cacheDir), "application/json")
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        val powerOffBtn = UiHelper.secondaryButton(context, tr("Turn PS5 off")) {
            Thread {
                val ok = service.requestPs5PowerOff()
                (context as? android.app.Activity)?.runOnUiThread {
                    UiHelper.toast(context, if (ok) tr("Turning PS5 off…") else tr("Not connected to PS5 helper"))
                }
            }.start()
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        utilRow.addView(diagBtn)
        utilRow.addView(UiHelper.space(context, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 8), 1)
        })
        utilRow.addView(powerOffBtn)
        root.addView(utilRow)
        root.addView(UiHelper.space(context, 6))

        root.addView(
            UiHelper.secondaryButton(context, tr("Forget all saved connections")) {
                AlertDialog.Builder(context)
                    .setTitle(tr("Forget saved connections?"))
                    .setPositiveButton(android.R.string.ok) { _, _ -> service.forgetAll() }
                    .setNegativeButton(android.R.string.cancel, null)
                    .show()
            }
        )

        fun renderDynamicStage(state: OrbitUiState) {
            dynamicStageBox.removeAllViews()

            val infoLine = buildString {
                if (!state.firmware.isNullOrBlank()) append("${tr("Firmware")} ${state.firmware}")
                if (!state.helperVersion.isNullOrBlank()) {
                    if (isNotEmpty()) append(" • ")
                    append("${tr("Helper")} v${state.helperVersion}")
                }
                if (!state.user.isNullOrBlank()) {
                    if (isNotEmpty()) append(" • ")
                    append(state.user)
                }
                if (!state.autostartState.isNullOrBlank()) {
                    if (isNotEmpty()) append(" • ")
                    append("${tr("Autoload")}: ${tr(state.autostartState)}")
                }
            }
            if (infoLine.isNotEmpty()) {
                dynamicStageBox.addView(UiHelper.bodyText(context, infoLine, muted = true, sizeSp = 12f))
                dynamicStageBox.addView(UiHelper.space(context, 6))
            }

            when (state.stage) {
                OrbitStage.TRUST -> {
                    val codeInput = UiHelper.inputField(
                        context,
                        tr("6-digit trust code on PS5"),
                        "",
                        InputType.TYPE_CLASS_NUMBER
                    )
                    dynamicStageBox.addView(codeInput)
                    dynamicStageBox.addView(UiHelper.space(context, 6))
                    dynamicStageBox.addView(
                        UiHelper.primaryButton(context, tr("Trust console")) {
                            service.trustCode(codeInput.text.toString())
                        }
                    )
                }

                OrbitStage.PAIR -> {
                    dynamicStageBox.addView(
                        UiHelper.primaryButton(context, tr("Pair with console")) {
                            service.pairWithHelper()
                        }
                    )
                    if (state.canPrepare || state.canRestore) {
                        dynamicStageBox.addView(UiHelper.space(context, 6))
                        val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
                        if (state.canPrepare) {
                            row.addView(
                                UiHelper.secondaryButton(context, tr("Account setup")) {
                                    service.reviewPreparation("prepare")
                                }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
                            )
                        }
                        if (state.canRestore) {
                            if (row.childCount > 0) {
                                row.addView(UiHelper.space(context, 1).apply {
                                    layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 8), 1)
                                })
                            }
                            row.addView(
                                UiHelper.secondaryButton(context, tr("Restore account")) {
                                    service.reviewPreparation("restore")
                                }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
                            )
                        }
                        dynamicStageBox.addView(row)
                    }
                }

                OrbitStage.ACTIVATION, OrbitStage.RECOVERY -> {
                    val prep = state.preparation
                    if (prep != null) {
                        val card = UiHelper.cardContainer(context)
                        card.addView(
                            UiHelper.bodyText(
                                context,
                                "${tr("Profile")}: ${prep.identity} (${if (prep.recovering) tr("Recover") else tr("Setup")})"
                            )
                        )
                        val warnCheck = CheckBox(context).apply {
                            text = tr("I understand this changes the offline PSN account status on this user")
                            setTextColor(UiHelper.CREAM)
                        }
                        card.addView(warnCheck)
                        val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
                        row.addView(
                            UiHelper.primaryButton(context, tr("Apply")) {
                                if (!warnCheck.isChecked) {
                                    UiHelper.toast(context, tr("Confirm the account warning first"))
                                } else {
                                    service.applyPreparation(prep.kind, true)
                                }
                            }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
                        )
                        row.addView(UiHelper.space(context, 1).apply {
                            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 8), 1)
                        })
                        row.addView(
                            UiHelper.secondaryButton(context, tr("Cancel")) {
                                service.clearPreparationPreview()
                            }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
                        )
                        card.addView(row)
                        dynamicStageBox.addView(card)
                    }
                }

                OrbitStage.READY -> {
                    if (state.games.isNotEmpty()) {
                        val gameOptions = listOf(InstalledGame("", tr("Home screen (no game)"), "")) + state.games
                        val curIdx = gameOptions.indexOfFirst { it.id == state.selectedGameId }.coerceAtLeast(0)
                        dynamicStageBox.addView(
                            UiHelper.optionSpinner(
                                context,
                                tr("Start in game"),
                                gameOptions,
                                curIdx,
                                labelOf = { if (it.id.isEmpty()) it.name else "${it.name} [${it.platform}]" }
                            ) { _, g ->
                                service.selectGame(g.id)
                            }
                        )
                    }
                }

                else -> Unit
            }
        }

        if (activateDiscovery) {
            service.discoveryManager.active = true
        }

        val uiJob = scope.launch {
            combine(service.uiState, service.discoveryManager.discoveredHosts) { st, disc -> st to disc }
                .collect { (st, disc) ->
                    stageText.text = UiHelper.stageLabel(st.stage) +
                        if (st.busy) " • ${tr("Working…")}" else ""
                    msgText.text = st.message.ifBlank { tr("Ready to connect") }
                    errText.text = st.error.orEmpty()
                    errText.visibility = if (st.error.isNullOrBlank()) View.GONE else View.VISIBLE
                    cancelBtn.visibility = if (st.busy && st.cancellable) View.VISIBLE else View.GONE

                    if (hostInput.text.isBlank() && st.host.isNotBlank()) {
                        hostInput.setText(st.host)
                    }

                    // Render saved consoles
                    savedConsolesBox.removeAllViews()
                    if (st.consoles.isEmpty()) {
                        savedConsolesBox.addView(UiHelper.bodyText(context, tr("No saved consoles yet"), muted = true, sizeSp = 12f))
                    } else {
                        for (c in st.consoles) {
                            val card = UiHelper.cardContainer(context)
                            val title = "${if (c.selected) "▶ " else ""}${c.name.ifBlank { c.consoleName.ifBlank { c.host } }}"
                            val sub = "${c.host} • ${if (c.paired) tr("Paired") else tr("Not paired")}" +
                                if (c.isManualChiaki) " • ${tr("Chiaki PIN")}" else " • ${tr("PS5 Helper")}"
                            card.addView(UiHelper.bodyText(context, title))
                            card.addView(UiHelper.bodyText(context, sub, muted = true, sizeSp = 12f))
                            val acts = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
                            if (!c.selected) {
                                acts.addView(UiHelper.primaryButton(context, tr("Use")) {
                                    hostInput.setText(c.host)
                                    service.selectSavedConsole(c.host)
                                })
                                acts.addView(UiHelper.space(context, 1).apply {
                                    layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 6), 1)
                                })
                            } else {
                                acts.addView(UiHelper.secondaryButton(context, tr("Wake up")) {
                                    service.sendWakeupToSelected()
                                    UiHelper.toast(context, tr("Wakeup packet sent"))
                                })
                                acts.addView(UiHelper.space(context, 1).apply {
                                    layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 6), 1)
                                })
                            }
                            acts.addView(UiHelper.secondaryButton(context, tr("Rename")) {
                                val inp = UiHelper.inputField(context, tr("Console name"), c.name)
                                AlertDialog.Builder(context)
                                    .setTitle(tr("Rename"))
                                    .setView(inp)
                                    .setPositiveButton(android.R.string.ok) { _, _ ->
                                        service.renameConsole(c.host, inp.text.toString())
                                    }
                                    .setNegativeButton(android.R.string.cancel, null)
                                    .show()
                            })
                            acts.addView(UiHelper.space(context, 1).apply {
                                layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 6), 1)
                            })
                            acts.addView(UiHelper.secondaryButton(context, tr("Remove")) {
                                service.removeConsole(c.host)
                            })
                            card.addView(UiHelper.space(context, 4))
                            card.addView(acts)
                            savedConsolesBox.addView(card)
                            savedConsolesBox.addView(UiHelper.space(context, 4))
                        }
                    }

                    // Render discovery list
                    discoveryListBox.removeAllViews()
                    if (disc.isEmpty()) {
                        discoveryStatus.text = tr("Scanning local network for PS5 / PS4…")
                    } else {
                        discoveryStatus.text = "${disc.size} ${tr("console(s) found on LAN")}"
                        for (d in disc) {
                            val card = UiHelper.cardContainer(context)
                            val badge = when (d.state) {
                                DiscoveryHost.State.READY -> tr("Awake")
                                DiscoveryHost.State.STANDBY -> tr("Rest Mode")
                                DiscoveryHost.State.UNKNOWN -> "?"
                            }
                            val type = if (d.isPS5) "PS5" else "PS4"
                            val name = d.hostName ?: d.hostType ?: type
                            card.addView(UiHelper.bodyText(context, "$name ($type • $badge)"))
                            card.addView(
                                UiHelper.bodyText(
                                    context,
                                    "${d.hostAddr ?: ""} • ${tr("Firmware")} ${d.systemVersion ?: "-"}" +
                                        (d.runningAppName?.let { " • $it" } ?: ""),
                                    muted = true,
                                    sizeSp = 12f
                                )
                            )
                            val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
                            val addr = d.hostAddr.orEmpty()
                            row.addView(UiHelper.primaryButton(context, tr("Select")) {
                                hostInput.setText(addr)
                                if (d.isPS5) service.findConsole(addr) else showManualChiakiPairDialog(context, service, addr, isPs5 = false)
                            })
                            row.addView(UiHelper.space(context, 1).apply {
                                layoutParams = LinearLayout.LayoutParams(UiHelper.dp(context, 6), 1)
                            })
                            row.addView(UiHelper.secondaryButton(context, tr("PIN Pair")) {
                                showManualChiakiPairDialog(context, service, addr, isPs5 = d.isPS5)
                            })
                            card.addView(UiHelper.space(context, 4))
                            card.addView(row)
                            discoveryListBox.addView(card)
                            discoveryListBox.addView(UiHelper.space(context, 4))
                        }
                    }

                    // Render Orbit Link status
                    val li = st.linkInfo
                    linkStatusText.text = when {
                        !li.available && !li.configured -> tr("Orbit Link: not configured")
                        li.online -> "${tr("Orbit Link: Online")} (${li.route ?: "away"})"
                        li.configured -> tr("Orbit Link: Configured (connecting…)")
                        else -> tr("Orbit Link: Off")
                    }
                    linkStatusText.setTextColor(if (li.online) UiHelper.OK else UiHelper.CREAM)
                    linkPathText.text = buildString {
                        if (!li.path.isNullOrBlank()) append(li.path)
                        if (li.rttMs != null) {
                            if (isNotEmpty()) append(" • ")
                            append("${li.rttMs} ms")
                        }
                    }

                    renderDynamicStage(st)
                }
        }

        return root to uiJob
    }

    fun show(
        context: Context,
        service: OrbitService,
        scope: CoroutineScope
    ) {
        val (root, uiJob) = buildView(context, service, scope)
        val dlg = UiHelper.showDialog(context, tr("Console setup"), root) {
            service.discoveryManager.active = false
            uiJob.cancel()
        }
        dlg.setOnDismissListener {
            service.discoveryManager.active = false
            uiJob.cancel()
        }
    }

    private fun showManualChiakiPairDialog(
        context: Context,
        service: OrbitService,
        initialHost: String,
        isPs5: Boolean = true
    ) {
        val box = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        val targets = listOf(Target.PS5_1, Target.PS4_10, Target.PS4_9, Target.PS4_8)
        var chosenTarget = if (isPs5) Target.PS5_1 else Target.PS4_10
        box.addView(
            UiHelper.optionSpinner(
                context,
                tr("Console type"),
                targets,
                targets.indexOf(chosenTarget),
                labelOf = { it.name.replace('_', ' ') }
            ) { _, t -> chosenTarget = t }
        )

        val ipInput = UiHelper.inputField(context, "192.168.1.50", initialHost)
        val pinInput = UiHelper.inputField(context, tr("8-digit PIN from Remote Play Settings"), "", InputType.TYPE_CLASS_NUMBER)
        val onlineIdInput = UiHelper.inputField(context, tr("PSN Online ID (PS4 < 7.0)"), "")
        val accountIdInput = UiHelper.inputField(context, tr("PSN Account ID Base64 (PS5 / PS4 7.0+)"), "")
        val (bcastRow, bcastSw) = UiHelper.switchRow(context, tr("Broadcast search"), null, false) {}

        box.addView(UiHelper.space(context, 6))
        box.addView(ipInput)
        box.addView(UiHelper.space(context, 4))
        box.addView(pinInput)
        box.addView(UiHelper.space(context, 4))
        box.addView(accountIdInput)
        box.addView(UiHelper.space(context, 4))
        box.addView(onlineIdInput)
        box.addView(bcastRow)
        box.addView(UiHelper.space(context, 8))

        lateinit var dlg: AlertDialog
        box.addView(
            UiHelper.primaryButton(context, tr("Pair")) {
                val pin = pinInput.text.toString().trim().toIntOrNull()
                if (pin == null) {
                    UiHelper.toast(context, tr("Enter an 8-digit numeric PIN"))
                    return@primaryButton
                }
                service.pairManualChiaki(
                    hostInput = ipInput.text.toString(),
                    target = chosenTarget,
                    pin = pin,
                    psnAccountIdBase64 = accountIdInput.text.toString(),
                    psnOnlineId = onlineIdInput.text.toString().ifBlank { null },
                    broadcast = bcastSw.isChecked
                )
                dlg.dismiss()
            }
        )
        dlg = UiHelper.showDialog(context, tr("Standard PIN Pairing"), box)
    }

    fun shareGeneratedFile(context: Context, file: java.io.File, mime: String) {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        val share = Intent(Intent.ACTION_SEND).apply {
            type = mime
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        context.startActivity(Intent.createChooser(share, file.name))
    }
}

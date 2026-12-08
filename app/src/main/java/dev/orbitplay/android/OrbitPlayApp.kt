package dev.orbitplay.android

import android.app.Application
import dev.orbitplay.android.service.OrbitService

class OrbitPlayApp : Application() {
    lateinit var service: OrbitService
        private set

    override fun onCreate() {
        super.onCreate()
        service = OrbitService(this)
    }
}

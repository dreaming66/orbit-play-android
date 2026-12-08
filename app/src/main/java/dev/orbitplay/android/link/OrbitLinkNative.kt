package dev.orbitplay.android.link

object OrbitLinkNative {
    init {
        System.loadLibrary("chiaki-jni")
    }

    @JvmStatic external fun nativeStart(dataDir: String, deviceName: String): Int
    @JvmStatic external fun nativeStop()
    @JvmStatic external fun nativeIsRunning(): Boolean
    @JvmStatic external fun nativeCall(action: String, fieldsJson: String): String
    @JvmStatic external fun nativeLastError(): String
}

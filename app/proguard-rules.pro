-keep class dev.orbitplay.android.lib.** { *; }
-keep class dev.orbitplay.android.link.** { *; }
-keep class dev.orbitplay.android.data.** { *; }
-keep class dev.orbitplay.android.protocol.** { *; }
-keepclassmembers class * {
    @com.squareup.moshi.Json *;
    @com.squareup.moshi.JsonClass *;
}
-keepclassmembers class * extends androidx.room.RoomDatabase { *; }
-dontwarn kotlinx.parcelize.**

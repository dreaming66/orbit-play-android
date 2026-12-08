package dev.orbitplay.android.i18n

import android.content.Context
import org.json.JSONObject
import java.util.Locale

object OrbitI18n {
    data class LanguageOption(val code: String, val displayName: String)

    val LANGUAGES = listOf(
        LanguageOption("en", "English"),
        LanguageOption("id", "Bahasa Indonesia"),
        LanguageOption("cs", "Čeština"),
        LanguageOption("da", "Dansk"),
        LanguageOption("de", "Deutsch"),
        LanguageOption("es", "Español"),
        LanguageOption("fr", "Français"),
        LanguageOption("it", "Italiano"),
        LanguageOption("hu", "Magyar"),
        LanguageOption("nl", "Nederlands"),
        LanguageOption("nb", "Norsk bokmål"),
        LanguageOption("pl", "Polski"),
        LanguageOption("pt-BR", "Português (Brasil)"),
        LanguageOption("pt-PT", "Português (Portugal)"),
        LanguageOption("ro", "Română"),
        LanguageOption("fi", "Suomi"),
        LanguageOption("sv", "Svenska"),
        LanguageOption("tr", "Türkçe"),
        LanguageOption("el", "Ελληνικά"),
        LanguageOption("ru", "Русский"),
        LanguageOption("uk", "Українська"),
        LanguageOption("ar", "العربية"),
        LanguageOption("ja", "日本語"),
        LanguageOption("ko", "한국어"),
        LanguageOption("zh-Hans", "简体中文"),
        LanguageOption("zh-Hant", "繁體中文")
    )

    private val codes = LANGUAGES.map { it.code }.toSet()

    @Volatile
    private var appContext: Context? = null

    @Volatile
    private var currentCode: String = "en"

    @Volatile
    private var table: Map<String, String> = emptyMap()

    fun init(context: Context, savedLanguageCode: String?) {
        appContext = context.applicationContext
        val chosen = if (!savedLanguageCode.isNullOrBlank() && savedLanguageCode in codes) {
            savedLanguageCode
        } else {
            matchLocale(Locale.getDefault())
        }
        setLanguage(chosen)
    }

    fun matchLocale(locale: Locale): String {
        val tag = locale.toLanguageTag().lowercase(Locale.ROOT).replace('_', '-')
        val parts = tag.split('-')
        val base = parts.firstOrNull().orEmpty()
        return when (base) {
            "pt" -> if (parts.size == 1 || "br" in parts) "pt-BR" else "pt-PT"
            "zh" -> if (parts.any { it in setOf("hant", "tw", "hk", "mo") }) "zh-Hant" else "zh-Hans"
            "no", "nn" -> "nb"
            else -> if (base in codes) base else "en"
        }
    }

    fun setLanguage(code: String?): String {
        val target = if (code != null && code in codes) code else matchLocale(Locale.getDefault())
        currentCode = target
        table = if (target == "en") {
            emptyMap()
        } else {
            loadCatalogue(target)
        }
        return target
    }

    fun currentLanguage(): String = currentCode

    fun isRtl(): Boolean = currentCode == "ar"

    private fun loadCatalogue(code: String): Map<String, String> {
        val ctx = appContext ?: return emptyMap()
        return try {
            val raw = ctx.assets.open("i18n/$code.json").bufferedReader(Charsets.UTF_8).use { it.readText() }
            val json = JSONObject(raw)
            val map = HashMap<String, String>(json.length())
            val keys = json.keys()
            while (keys.hasNext()) {
                val key = keys.next()
                val value = json.optString(key, "")
                if (value.isNotEmpty()) map[key] = value
            }
            map
        } catch (_: Exception) {
            emptyMap()
        }
    }

    fun tr(english: String, vararg args: Pair<String, Any?>): String {
        var out = table[english] ?: english
        for ((k, v) in args) {
            out = out.replace("{$k}", v?.toString().orEmpty())
        }
        return out
    }
}

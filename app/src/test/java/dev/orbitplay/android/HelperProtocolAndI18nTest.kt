package dev.orbitplay.android

import dev.orbitplay.android.i18n.OrbitI18n
import dev.orbitplay.android.protocol.HelperProtocol
import org.junit.Assert.*
import org.junit.Test
import java.util.Locale

class HelperProtocolAndI18nTest {
    @Test
    fun lanAddressAcceptsOnlyPrivateIpv4() {
        assertEquals("192.168.1.50", HelperProtocol.lanAddress(" 192.168.1.50 "))
        assertEquals("10.0.0.12", HelperProtocol.lanAddress("10.0.0.12"))
        assertEquals("172.16.0.5", HelperProtocol.lanAddress("172.16.0.5"))
        assertEquals("172.31.255.4", HelperProtocol.lanAddress("172.31.255.4"))

        assertFalse(HelperProtocol.isPrivateAddress("8.8.8.8"))
        assertFalse(HelperProtocol.isPrivateAddress("127.0.0.1"))
        assertFalse(HelperProtocol.isPrivateAddress("172.15.0.1"))
        assertFalse(HelperProtocol.isPrivateAddress("172.32.0.1"))
        assertFalse(HelperProtocol.isPrivateAddress("192.168.01.1"))
        assertFalse(HelperProtocol.isPrivateAddress("256.1.1.1"))
        assertFalse(HelperProtocol.isPrivateAddress("not-an-ip"))
    }

    @Test
    fun i18nCoversAll26LanguagesAndMatchesLocales() {
        assertEquals(26, OrbitI18n.LANGUAGES.size)
        assertEquals("zh-Hans", OrbitI18n.matchLocale(Locale.SIMPLIFIED_CHINESE))
        assertEquals("zh-Hant", OrbitI18n.matchLocale(Locale.TRADITIONAL_CHINESE))
        assertEquals("pt-BR", OrbitI18n.matchLocale(Locale("pt", "BR")))
        assertEquals("pt-PT", OrbitI18n.matchLocale(Locale("pt", "PT")))
        assertEquals("nb", OrbitI18n.matchLocale(Locale("nn")))
        assertEquals("ja", OrbitI18n.matchLocale(Locale.JAPANESE))
        assertEquals("en", OrbitI18n.matchLocale(Locale("xx")))
    }
}

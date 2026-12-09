package dev.orbitplay.android.protocol

import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.charset.StandardCharsets
import java.util.concurrent.atomic.AtomicInteger

class HelperClientKeepAliveTest {
    @Test
    fun reusesPersistentTcpConnectionWhenServerSupportsKeepAlive() {
        val acceptedConnections = AtomicInteger(0)
        val server = ServerSocket(0, 8, InetAddress.getByName("127.0.0.1"))
        val worker = Thread {
            server.use { srv ->
                val sock = srv.accept()
                acceptedConnections.incrementAndGet()
                sock.use { s ->
                    val inp = BufferedInputStream(s.getInputStream())
                    val out = s.getOutputStream()
                    repeat(3) { idx ->
                        val header = readHttpHeader(inp) ?: return@repeat
                        check(header.contains("Connection: keep-alive", ignoreCase = true)) {
                            "Missing keep-alive header: $header"
                        }
                        val body = """{"seq":$idx}""".toByteArray(StandardCharsets.UTF_8)
                        val resp = (
                            "HTTP/1.1 200 OK\r\n" +
                                "Content-Type: application/json\r\n" +
                                "Content-Length: ${body.size}\r\n" +
                                "Connection: keep-alive\r\n\r\n"
                            ).toByteArray(StandardCharsets.US_ASCII)
                        out.write(resp)
                        out.write(body)
                        out.flush()
                    }
                }
            }
        }
        worker.start()

        val client = HelperClient("10.23.0.2", via = "127.0.0.1" to server.localPort, timeoutMs = 2000)
        try {
            assertEquals(0, client.request("GET", "/v1/health").getInt("seq"))
            assertEquals(1, client.request("GET", "/v1/status").getInt("seq"))
            assertEquals(2, client.request("GET", "/v1/games").getInt("seq"))
        } finally {
            client.close()
        }
        worker.join(2000)
        assertEquals(1, acceptedConnections.get())
    }

    @Test
    fun retriesFreshSocketWhenServerClosesIdleKeepAliveConnection() {
        val acceptedConnections = AtomicInteger(0)
        val server = ServerSocket(0, 8, InetAddress.getByName("127.0.0.1"))
        val worker = Thread {
            server.use { srv ->
                // First connection answers once and immediately closes without Connection: close header
                val first = srv.accept()
                acceptedConnections.incrementAndGet()
                first.use { s ->
                    val inp = BufferedInputStream(s.getInputStream())
                    readHttpHeader(inp)
                    val body = """{"ok":1}""".toByteArray(StandardCharsets.UTF_8)
                    s.getOutputStream().write(
                        ("HTTP/1.1 200 OK\r\nContent-Length: ${body.size}\r\n\r\n").toByteArray(StandardCharsets.US_ASCII) + body
                    )
                    s.getOutputStream().flush()
                }
                // Second connection accepts retry transparently
                val second = srv.accept()
                acceptedConnections.incrementAndGet()
                second.use { s ->
                    val inp = BufferedInputStream(s.getInputStream())
                    readHttpHeader(inp)
                    val body = """{"ok":2}""".toByteArray(StandardCharsets.UTF_8)
                    s.getOutputStream().write(
                        ("HTTP/1.1 200 OK\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n").toByteArray(StandardCharsets.US_ASCII) + body
                    )
                    s.getOutputStream().flush()
                }
            }
        }
        worker.start()

        val client = HelperClient("10.23.0.2", via = "127.0.0.1" to server.localPort, timeoutMs = 2000)
        try {
            assertEquals(1, client.request("GET", "/v1/health").getInt("ok"))
            assertEquals(2, client.request("GET", "/v1/status").getInt("ok"))
        } finally {
            client.close()
        }
        worker.join(2000)
        assertEquals(2, acceptedConnections.get())
    }

    private fun readHttpHeader(inp: BufferedInputStream): String? {
        val buf = ByteArrayOutputStream()
        var state = 0
        while (buf.size() < 8192) {
            val b = inp.read()
            if (b < 0) return null
            buf.write(b)
            state = when (state) {
                0 -> if (b == '\r'.code) 1 else 0
                1 -> if (b == '\n'.code) 2 else if (b == '\r'.code) 1 else 0
                2 -> if (b == '\r'.code) 3 else 0
                3 -> if (b == '\n'.code) return String(buf.toByteArray(), StandardCharsets.US_ASCII) else 0
                else -> 0
            }
        }
        return null
    }
}

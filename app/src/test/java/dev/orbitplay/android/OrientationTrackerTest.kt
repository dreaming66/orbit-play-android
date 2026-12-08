package dev.orbitplay.android

import dev.orbitplay.android.input.OrientationTracker
import org.junit.Assert.*
import org.junit.Test
import kotlin.math.abs
import kotlin.math.sqrt

class OrientationTrackerTest {
    @Test
    fun resetAndGravityProducesUnitQuaternion() {
        val tracker = OrientationTracker()
        tracker.updateAccel(0f, 1f, 0f)
        tracker.updateGyro(0f, 0f, 0f, 1_000_000_000L)
        tracker.updateGyro(0.5f, -0.2f, 0.1f, 1_016_000_000L)

        val snap = tracker.snapshot()
        val norm = sqrt(
            snap.orientX * snap.orientX +
                snap.orientY * snap.orientY +
                snap.orientZ * snap.orientZ +
                snap.orientW * snap.orientW
        )
        assertEquals(1.0f, norm, 1e-4f)
        assertTrue(abs(snap.orientX) > 0.001f)

        tracker.reset()
        val resetSnap = tracker.snapshot()
        assertEquals(0f, resetSnap.orientX, 1e-6f)
        assertEquals(0f, resetSnap.orientY, 1e-6f)
        assertEquals(0f, resetSnap.orientZ, 1e-6f)
        assertEquals(1f, resetSnap.orientW, 1e-6f)
    }

    @Test
    fun excessiveDtIsClampedWithoutExploding() {
        val tracker = OrientationTracker()
        tracker.updateAccel(0f, 1f, 0f)
        tracker.updateGyro(0f, 0f, 0f, 1_000_000_000L)
        tracker.updateGyro(5f, 0f, 0f, 10_000_000_000L) // 9-second gap

        val snap = tracker.snapshot()
        val norm = sqrt(
            snap.orientX * snap.orientX +
                snap.orientY * snap.orientY +
                snap.orientZ * snap.orientZ +
                snap.orientW * snap.orientW
        )
        assertEquals(1.0f, norm, 1e-4f)
    }
}

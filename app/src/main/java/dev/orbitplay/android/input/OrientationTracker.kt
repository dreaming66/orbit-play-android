package dev.orbitplay.android.input

import kotlin.math.abs
import kotlin.math.sqrt

/**
 * Madgwick IMU orientation tracker ported from Orbit Play's motion.py.
 * Outputs PlayStation DualSense axes:
 * +X right, +Y up, +Z toward user, and unit quaternion (x, y, z, w).
 */
class OrientationTracker(
    private val beta: Float = 0.08f
) {
    private var qw = 1f
    private var qx = 0f
    private var qy = 0f
    private var qz = 0f

    private var lastGyroTimeNs: Long = 0L
    private var ax = 0f
    private var ay = 1f
    private var az = 0f
    private var gx = 0f
    private var gy = 0f
    private var gz = 0f

    @Synchronized
    fun reset() {
        qw = 1f
        qx = 0f
        qy = 0f
        qz = 0f
        lastGyroTimeNs = 0L
    }

    @Synchronized
    fun updateAccel(xG: Float, yG: Float, zG: Float) {
        ax = xG
        ay = yG
        az = zG
    }

    /**
     * @param gxRad Angular velocity X in rad/s (PlayStation axes)
     * @param gyRad Angular velocity Y in rad/s
     * @param gzRad Angular velocity Z in rad/s
     * @param timestampNs Sensor timestamp in nanoseconds
     */
    @Synchronized
    fun updateGyro(gxRad: Float, gyRad: Float, gzRad: Float, timestampNs: Long) {
        gx = gxRad
        gy = gyRad
        gz = gzRad

        val prevNs = lastGyroTimeNs
        lastGyroTimeNs = timestampNs
        if (prevNs <= 0L || timestampNs <= prevNs) return

        val rawDt = (timestampNs - prevNs) * 1e-9f
        val dt = rawDt.coerceIn(1f / 1000f, 1f / 15f)

        var w = qw
        var x = qx
        var y = qy
        var z = qz

        var dw = 0.5f * (-x * gxRad - y * gyRad - z * gzRad)
        var dx = 0.5f * (w * gxRad + y * gzRad - z * gyRad)
        var dy = 0.5f * (w * gyRad - x * gzRad + z * gxRad)
        var dz = 0.5f * (w * gzRad + x * gyRad - y * gxRad)

        val accelNorm = sqrt(ax * ax + ay * ay + az * az)
        if (accelNorm in 0.3f..2.5f) {
            val nax = ax / accelNorm
            val nay = ay / accelNorm
            val naz = az / accelNorm

            val f0 = 2f * (x * y + w * z) - nay
            val f1 = 2f * (0.5f - x * x - z * z) - nay
            val f2 = 2f * (y * z - w * x) - naz
            val still = maxOf(abs(gxRad), abs(gyRad), abs(gzRad))

            if (still > 0.02f || abs(f0) + abs(f1) + abs(f2) > 0.02f) {
                val gw = 2f * z * f0 - 2f * x * f2
                val gxStep = 2f * y * f0 - 4f * x * f1 - 2f * w * f2
                val gyStep = 2f * x * f0 + 2f * z * f2
                val gzStep = 2f * w * f0 - 4f * z * f1 + 2f * y * f2
                val gn = sqrt(gw * gw + gxStep * gxStep + gyStep * gyStep + gzStep * gzStep)
                if (gn > 1e-6f) {
                    dw -= beta * gw / gn
                    dx -= beta * gxStep / gn
                    dy -= beta * gyStep / gn
                    dz -= beta * gzStep / gn
                }
            }
        }

        w += dw * dt
        x += dx * dt
        y += dy * dt
        z += dz * dt
        val qn = sqrt(w * w + x * x + y * y + z * z)
        if (qn > 1e-6f) {
            qw = w / qn
            qx = x / qn
            qy = y / qn
            qz = z / qn
        } else {
            reset()
        }
    }

    @Synchronized
    fun snapshot(): MotionSnapshot = MotionSnapshot(
        gyroX = gx,
        gyroY = gy,
        gyroZ = gz,
        accelX = ax,
        accelY = ay,
        accelZ = az,
        orientX = qx,
        orientY = qy,
        orientZ = qz,
        orientW = qw
    )

    data class MotionSnapshot(
        val gyroX: Float,
        val gyroY: Float,
        val gyroZ: Float,
        val accelX: Float,
        val accelY: Float,
        val accelZ: Float,
        val orientX: Float,
        val orientY: Float,
        val orientZ: Float,
        val orientW: Float
    )
}

"""Controller motion for the console, computed as chiaki-ng does (lib/src/orientation.c).

SDL reports the accelerometer in m/s² and the gyroscope in rad/s. The console takes
the accelerometer in g, the gyroscope in rad/s and the controller's orientation as a
unit quaternion, which a Madgwick filter tracks from both.
"""
import math

GRAVITY = 9.80665  # SDL_STANDARD_GRAVITY
WARMUP_SAMPLES = 30
BETA_WARMUP, BETA_DEFAULT = 20.0, 0.05
FUZZ, FUZZ_WEIGHT, FUZZ_WEIGHT_2X = 0.0007, 0.75, 0.6
HALF = math.sqrt(.5)  # sine and cosine of 45°
REST = (0.0, 0.0, 0.0, 1.0)


def fuzz(current, previous):
    """chiaki-ng's input fuzz filter: tiny changes are held, small ones smoothed."""
    change = abs(current - previous)
    if change < FUZZ / 2:
        return previous
    if change < FUZZ:
        return FUZZ_WEIGHT * previous + (1 - FUZZ_WEIGHT) * current
    if change < FUZZ * 2:
        return FUZZ_WEIGHT_2X * previous + (1 - FUZZ_WEIGHT_2X) * current
    return current


class OrientationTracker:
    """Tracks the controller's orientation from its gyroscope and accelerometer samples."""

    def __init__(self):
        # Madgwick's frame is the controller's turned 90° around x.
        self.w, self.x, self.y, self.z = HALF, HALF, 0.0, 0.0
        self.samples = 0
        self.last = None

    def update(self, gyro, accel, seconds):
        """Add a sample (rad/s, g, monotonic seconds) and return the orientation (x, y, z, w)."""
        self.samples += 1
        if self.last is not None and seconds > self.last:
            self.step(gyro, accel, BETA_WARMUP if self.samples < WARMUP_SAMPLES else BETA_DEFAULT,
                      seconds - self.last)
        self.last = seconds
        return self.orientation()

    def orientation(self):
        # Turn Madgwick's frame back by -90° around x: at rest this is (0, 0, 0, 1).
        return (HALF * (self.x - self.w), HALF * (self.y + self.z),
                HALF * (self.z - self.y), HALF * (self.w + self.x))

    def step(self, gyro, accel, beta, seconds):
        """One step of Madgwick's IMU filter."""
        gx, gy, gz = gyro
        ax, ay, az = accel
        q0, q1, q2, q3 = self.w, self.x, self.y, self.z
        # Rate of change of the quaternion from the gyroscope
        dot0 = .5 * (-q1 * gx - q2 * gy - q3 * gz)
        dot1 = .5 * (q0 * gx + q2 * gz - q3 * gy)
        dot2 = .5 * (q0 * gy - q1 * gz + q3 * gx)
        dot3 = .5 * (q0 * gz + q1 * gy - q2 * gx)
        if ax or ay or az:
            norm = math.sqrt(ax * ax + ay * ay + az * az)
            ax, ay, az = ax / norm, ay / norm, az / norm
            # Gradient descent corrective step
            s0 = 4 * q0 * q2 * q2 + 2 * q2 * ax + 4 * q0 * q1 * q1 - 2 * q1 * ay
            s1 = (4 * q1 * q3 * q3 - 2 * q3 * ax + 4 * q0 * q0 * q1 - 2 * q0 * ay - 4 * q1
                  + 8 * q1 * q1 * q1 + 8 * q1 * q2 * q2 + 4 * q1 * az)
            s2 = (4 * q0 * q0 * q2 + 2 * q0 * ax + 4 * q2 * q3 * q3 - 2 * q3 * ay - 4 * q2
                  + 8 * q2 * q1 * q1 + 8 * q2 * q2 * q2 + 4 * q2 * az)
            s3 = 4 * q1 * q1 * q3 - 2 * q1 * ax + 4 * q2 * q2 * q3 - 2 * q2 * ay
            norm = s0 * s0 + s1 * s1 + s2 * s2 + s3 * s3
            if norm > 0.000001:
                norm = math.sqrt(norm)
                dot0 -= beta * s0 / norm
                dot1 -= beta * s1 / norm
                dot2 -= beta * s2 / norm
                dot3 -= beta * s3 / norm
        q0, q1, q2, q3 = q0 + dot0 * seconds, q1 + dot1 * seconds, q2 + dot2 * seconds, q3 + dot3 * seconds
        norm = math.sqrt(q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3)
        self.w, self.x = fuzz(q0 / norm, self.w), fuzz(q1 / norm, self.x)
        self.y, self.z = fuzz(q2 / norm, self.y), fuzz(q3 / norm, self.z)

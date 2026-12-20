package net.puck.watch

/**
 * What a touch on Puck's screen means. One tap acts at once (talk, finish, interrupt). Three in a row
 * mean "be quiet": everything stops. The ones in between do nothing: a tap that stopped Puck talking
 * used to be followed, in a hurry, by one that set it listening again, which is the opposite of what
 * somebody tapping at it wants (2026-12-15). Tapping on and on stays quiet.
 */
class Taps(private val gapMs: Long = 700, private val restMs: Long = 1500) {
    enum class Means { Act, Nothing, Quiet }

    private var count = 0
    private var last = Long.MIN_VALUE / 2
    private var quietAt = Long.MIN_VALUE / 2

    /** [now]: a clock that only goes forward, in milliseconds. */
    fun tap(now: Long): Means {
        count = if (now - last <= gapMs) count + 1 else 1
        last = now
        return when {
            count == 3 -> { quietAt = now; Means.Quiet }
            count > 1 -> Means.Nothing
            now - quietAt < restMs -> Means.Nothing   // still at it, a little slower
            else -> Means.Act
        }
    }
}

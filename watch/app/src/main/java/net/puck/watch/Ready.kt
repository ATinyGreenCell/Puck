package net.puck.watch

import android.os.SystemClock
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.async
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

/**
 * The way to Puck, got ready before the tap that takes it.
 *
 * From a tap to being heard it is six round trips: the name looked up, TCP, TLS, the config check, the voice channel and its
 * hello. Over the phone's link each takes some 0.15 s, and a wake took 0.4 to 1.4 s (on the wrist, 2026-12-26). Only the last
 * two need the tap. The others are made as soon as one is likely: the way is found and asked as a tap would do it
 * (PuckClient.wayAhead), and the connection is kept, with what was answered, for [KEEP_MS]. The tap then opens the voice
 * channel on it (PuckClient.reach).
 *
 * When is a tap likely? As the wrist comes up: Wear OS asks for the tile afresh 0.1 s after the screen is lit, if it was asked
 * for more than a minute ago (PuckTile; tried on a virtual watch with 7.1, 2026-12-26). It could tell an app that its tile is
 * in view, too, but tells one that is made for Android 16 or later only once the tile has been left again. And while Puck's own
 * screen is lit and nobody talks (MainActivity).
 *
 * It is a head start and no more. Whatever is wrong with it (the network gone, the connection closed or dead, Puck restarted
 * since), the tap finds its way as ever, and hardly later. And before the tap it is the config check, and that is all: no
 * microphone, no conversation, no Wi-Fi woken. None of it while the watch is dark, locked or saving its battery
 * (PuckService.tapMayCome), or once [MOST] were begun for nobody.
 */
class Ready(private val now: () -> Long = { SystemClock.elapsedRealtime() }) {
    /** A way that was found and asked ahead. [since]: when that began, so its answer is no older than that says. (Not when it
     *  came: the watch may have slept in the middle of it, with the answer waiting.) */
    class Made(val way: PuckClient.Way, val voice: ServerCheck.Voice, val since: Long) {
        /** Its connection is closed, unless a conversation has it. (On a thread of OkHttp's: whoever says so may be the
         *  screen's, which may not touch the network.) */
        fun close() = way.http.run { dispatcher.executorService.execute { connectionPool.evictAll() } }
    }

    /** What a tap finds: the way, or the one that is still [coming] (null: none was got ready, or too long ago); and how many
     *  were begun since the last tap, which is what this costs (the server's log has it: bodies.py, start_line). */
    class Taken(val coming: Deferred<Made?>?, val times: Int)

    private var coming: Deferred<Made?>? = null
    private var since = 0L
    private var times = 0

    /** A tap may come: [find] finds the way for it, in [scope]. Not while there is one that is fresh enough, or on its way; and
     *  one that failed isn't tried again at once. */
    @Synchronized fun look(scope: CoroutineScope, find: suspend () -> Pair<PuckClient.Way, ServerCheck.Voice>?) {
        val at = now()
        coming?.let { if (at - since < (if (there(it)) AGAIN_MS else LIMIT_MS)) return else letGo(it) }
        coming = null
        if (times >= MOST) return
        since = at
        times++
        coming = scope.async {
            try {
                find()?.let { (way, voice) -> Made(way, voice, at) }
            } catch (e: Exception) {
                currentCoroutineContext().ensureActive()   // (a time limit inside is only a failure)
                null
            }
        }
    }

    /** The tap has come: what was got ready is its own, and nobody else's. */
    @Synchronized fun take(): Taken {
        val fresh = now() - since < KEEP_MS
        return Taken(coming?.takeIf { fresh }, times).also { if (!fresh) coming?.let(::letGo); coming = null; times = 0 }
    }

    /** No tap can come any more (Puck is off), or it would lead to where Puck isn't (Setup). */
    @Synchronized fun drop() {
        coming?.let(::letGo)
        coming = null
    }

    companion object {
        @OptIn(ExperimentalCoroutinesApi::class)
        private fun there(it: Deferred<Made?>) = it.isCompleted && it.getCompletionExceptionOrNull() == null && it.getCompleted() != null

        /** Nobody waits for it any more: what is under way ends, and a connection that is there is closed. Left to itself it
         *  stays for a minute that the watch is awake: one that slept in between had one open for each raise of the wrist (an
         *  audit, 2026-12-27). */
        @OptIn(ExperimentalCoroutinesApi::class)
        fun letGo(it: Deferred<Made?>) {
            it.cancel()
            if (there(it)) it.getCompleted()?.close()
        }

        /** For so long after it was begun it is good for a tap. An idle connection to Puck lasts longer (110 s and more, from
         *  away as at home), and so does the token that opens the voice channel at home (away.py, CHECK_TOKEN_S). */
        const val KEEP_MS = 60_000L
        /** ...and for so long no other is begun. (Less than the tile's minute: at its next asking there is a new one.) */
        const val AGAIN_MS = 45_000L
        /** One that failed, or still hangs, is in the way of another for only so long. */
        const val LIMIT_MS = 15_000L
        /** So many begun since the last tap, and no more until there is one: a day or so of raising the wrist, or two and a half
         *  hours of Puck's own screen being lit. A watch that is worn without Puck stops paying for it. */
        const val MOST = 200
        /** What a tap gives it before the way is looked for beside it as well. The two round trips that are left took up to
         *  0.4 s on the wrist; and a tap waits this long for a connection that is dead. */
        const val FIRST_MS = 600L
        /** ...and how long it has in all, once the way beside it has led nowhere. (Where nothing works, a tap was told so after ten
         *  seconds, which is what the hello of a channel may take. As long as the other is still trying it may take that.) */
        const val LAST_MS = 3_000L
    }
}

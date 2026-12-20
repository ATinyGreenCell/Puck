package net.puck.watch

import android.media.MediaCodec
import android.media.MediaFormat
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.tanh

/**
 * The platform's own Opus (c2.android.opus.*: libopus in C, Android 10+), not a Java port: the
 * Java one couldn't keep up with the microphone in a debug build, and native costs the watch less
 * battery for the same sound. Encoder: 16 kHz mono in, one 20 ms packet per output buffer (the
 * server takes any Opus packet size). Decoder: the server's 24 kHz Opus in, PCM at whatever rate
 * the codec says (48 kHz on this watch) out.
 */
class OpusEncoderNative(private val rate: Int, bitrate: Int) {
    /** The watch has no Opus encoder that starts. The Wear OS 3 emulator's is Codec2's, and Codec2 is switched off there
     *  (debug.stagefright.ccodec 0): MediaCodec says "Failed to initialize audio/opus". */
    class Missing(cause: Throwable) : Exception("no Opus encoder that starts", cause)

    private val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_OPUS)
    private val info = MediaCodec.BufferInfo()
    private var ptsUs = 0L

    init {
        val format = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_OPUS, rate, 1).apply {
            setInteger(MediaFormat.KEY_BIT_RATE, bitrate)
            setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, rate / 10 * 2)   // 100 ms of 16-bit samples
        }
        codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        codec.start()
    }

    /** PCM in; every finished Opus packet out through [packet]. */
    fun encode(pcm: ShortArray, packet: (ByteArray) -> Unit) {
        val index = codec.dequeueInputBuffer(20_000)
        if (index >= 0) {
            val buf = codec.getInputBuffer(index)!!
            buf.clear()
            buf.order(ByteOrder.nativeOrder()).asShortBuffer().put(pcm)
            codec.queueInputBuffer(index, 0, pcm.size * 2, ptsUs, 0)
            ptsUs += pcm.size * 1_000_000L / rate
        }
        drain(packet)
    }

    private fun drain(packet: (ByteArray) -> Unit) {
        while (true) {
            val out = codec.dequeueOutputBuffer(info, 0)
            if (out < 0) return
            if (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG == 0 && info.size > 0) {
                val buf = codec.getOutputBuffer(out)!!
                val bytes = ByteArray(info.size)
                buf.position(info.offset)
                buf.get(bytes)
                packet(bytes)
            }
            codec.releaseOutputBuffer(out, false)
        }
    }

    fun close() { runCatching { codec.stop() }; runCatching { codec.release() } }
}

class OpusDecoderNative(inputRate: Int) {
    private val codec = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_AUDIO_OPUS)
    private val info = MediaCodec.BufferInfo()
    private var ptsUs = 0L
    var outputRate = 48000
        private set

    init {
        val format = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_OPUS, 48000, 1)
        // OpusHead (RFC 7845): magic, version 1, 1 channel, no pre-skip (the server's stream has
        // none to skip), the input rate, no gain, mapping family 0.
        val head = ByteBuffer.allocate(19).order(ByteOrder.LITTLE_ENDIAN)
            .put("OpusHead".toByteArray()).put(1).put(1).putShort(0).putInt(inputRate).putShort(0).put(0)
        head.flip()
        format.setByteBuffer("csd-0", head)
        format.setByteBuffer("csd-1", ByteBuffer.allocate(8).order(ByteOrder.nativeOrder()).putLong(0L).flip() as ByteBuffer)
        format.setByteBuffer("csd-2", ByteBuffer.allocate(8).order(ByteOrder.nativeOrder()).putLong(80_000_000L).flip() as ByteBuffer)
        codec.configure(format, null, null, 0)
        codec.start()
    }

    /** One Opus packet in; whatever PCM is ready comes out through [pcm] (with its rate). */
    fun decode(packet: ByteArray, pcm: (ShortArray, Int) -> Unit) {
        val index = codec.dequeueInputBuffer(20_000)
        if (index >= 0) {
            val buf = codec.getInputBuffer(index)!!
            buf.clear()
            buf.put(packet)
            codec.queueInputBuffer(index, 0, packet.size, ptsUs, 0)
            ptsUs += 60_000
        }
        while (true) {
            val out = codec.dequeueOutputBuffer(info, 5_000)
            if (out == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                outputRate = codec.outputFormat.getInteger(MediaFormat.KEY_SAMPLE_RATE)
                continue
            }
            if (out < 0) return
            if (info.size > 0) {
                val buf = codec.getOutputBuffer(out)!!
                buf.position(info.offset)
                buf.limit(info.offset + info.size)
                val samples = ShortArray(info.size / 2)
                buf.order(ByteOrder.nativeOrder()).asShortBuffer().get(samples)
                pcm(samples, outputRate)
            }
            codec.releaseOutputBuffer(out, false)
        }
    }

    fun close() { runCatching { codec.stop() }; runCatching { codec.release() } }
}

/**
 * Puck's voice, made for a speaker a few millimetres across. Speech has most of its energy at
 * 200-600 Hz, where such a speaker makes almost nothing: what is left sounds thin, far away and
 * quiet ("as if from a condenser mic"). So, as phone assistants do:
 *   - a firm cut below ~350 Hz (2nd order): headroom the speaker can't use, given to loudness;
 *   - a presence lift around 2.5 kHz, where the speaker is efficient and speech is understood;
 *   - a compressor, so quiet syllables come up to the loud ones (loudness at the same peak);
 *   - a limiter at the end: never a clipped sample.
 */
class VoiceShaper {
    private var rate = 0
    private val hp = Biquad()
    private val presence = Biquad()
    private var env = 0f
    private var attack = 0f
    private var release = 0f

    private fun setup(r: Int) {
        rate = r
        hp.highpass(r, 350.0, 0.707)
        presence.peaking(r, 2500.0, 1.0, 6.0)
        attack = 1f - exp(-1f / (0.003f * r))    // 3 ms
        release = 1f - exp(-1f / (0.150f * r))   // 150 ms
    }

    fun process(pcm: ShortArray, r: Int) {
        if (r != rate) setup(r)
        for (i in pcm.indices) {
            var x = pcm[i] / 32768f
            x = presence.run(hp.run(x))
            val a = abs(x)
            env += (if (a > env) attack else release) * (a - env)
            // Above -30 dBFS, 4:1; then +14 dB back on: speech sits close to full scale.
            val levelDb = 20f * log10(env + 1e-6f)
            val overDb = levelDb + 30f
            val gainDb = (if (overDb > 0f) -overDb * (1f - 1f / 4f) else 0f) + 14f
            var y = x * 10f.pow(gainDb / 20f)
            val ay = abs(y)
            if (ay > 0.85f) y = kotlin.math.sign(y) * (0.85f + 0.15f * tanh((ay - 0.85f) / 0.15f))
            pcm[i] = (y * 32767f).toInt().toShort()
        }
    }

    /** RBJ cookbook biquad, transposed direct form II. */
    private class Biquad {
        private var b0 = 1f; private var b1 = 0f; private var b2 = 0f; private var a1 = 0f; private var a2 = 0f
        private var z1 = 0f; private var z2 = 0f

        fun highpass(rate: Int, f: Double, q: Double) {
            val w = 2 * PI * f / rate
            val alpha = sin(w) / (2 * q)
            val c = cos(w)
            set((1 + c) / 2, -(1 + c), (1 + c) / 2, 1 + alpha, -2 * c, 1 - alpha)
        }

        fun peaking(rate: Int, f: Double, q: Double, db: Double) {
            val a = 10.0.pow(db / 40)
            val w = 2 * PI * f / rate
            val alpha = sin(w) / (2 * q)
            val c = cos(w)
            set(1 + alpha * a, -2 * c, 1 - alpha * a, 1 + alpha / a, -2 * c, 1 - alpha / a)
        }

        private fun set(nb0: Double, nb1: Double, nb2: Double, na0: Double, na1: Double, na2: Double) {
            b0 = (nb0 / na0).toFloat(); b1 = (nb1 / na0).toFloat(); b2 = (nb2 / na0).toFloat()
            a1 = (na1 / na0).toFloat(); a2 = (na2 / na0).toFloat()
            z1 = 0f; z2 = 0f
        }

        fun run(x: Float): Float {
            val y = b0 * x + z1
            z1 = b1 * x - a1 * y + z2
            z2 = b2 * x - a2 * y
            return y
        }
    }
}

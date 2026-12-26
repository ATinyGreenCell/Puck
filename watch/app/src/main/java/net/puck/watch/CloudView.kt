package net.puck.watch

import android.content.Context
import android.opengl.GLES20
import android.opengl.GLSurfaceView
import android.view.Choreographer
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10

/**
 * The cloud on the screen: one buffer of dots a frame, drawn by the graphics chip as soft points of light
 * that add up where they meet. 30 frames a second while something is going on, 20 while Puck only
 * breathes, none when it can't be seen (dimmed, covered, left).
 */
class CloudView(context: Context, private val opening: Boolean = false) : GLSurfaceView(context), Choreographer.FrameCallback {
    private val cloud = Cloud()
    @Volatile var scene: Scene? = null
    @Volatile var level: Float = 0f
    @Volatile var lively = false
    /** Blackout mode: the dots in red only (Device.RED_ONLY). */
    @Volatile var red = false
    @Volatile private var push = 0f
    private var running = false

    init {
        setEGLContextClientVersion(2)
        setEGLConfigChooser(8, 8, 8, 0, 0, 0)
        preserveEGLContextOnPause = true
        setRenderer(Dots())
        renderMode = RENDERMODE_WHEN_DIRTY
        isClickable = false; isFocusable = false   // touches belong to the screen it is in
    }

    /** How much of the ring at the edge is lit, in [fillColour], over what the scene says; below 0: what the scene says.
     *  Something is being held down (RedFace): each frame, and not through the screen's state. */
    fun fill(share: Float, colour: Int) { fillColour = colour; filled = share }
    @Volatile private var filled = -1f
    @Volatile private var fillColour = 0

    /** Everything flies outward a little and comes back. */
    fun kick(strength: Float) { push = strength }

    fun run(on: Boolean) {
        if (on == running) return
        running = on
        if (on) { Choreographer.getInstance().postFrameCallback(this) } else Choreographer.getInstance().removeFrameCallback(this)
    }

    override fun doFrame(ns: Long) {
        if (!running) return
        requestRender()
        // The second or third frame from now: asked for every one, it woke 60 times a second to draw 20.
        Choreographer.getInstance().postFrameCallbackDelayed(this, if (lively) 25 else 41)
    }

    override fun onDetachedFromWindow() { run(false); super.onDetachedFromWindow() }

    private inner class Dots : Renderer {
        private val data = ByteBuffer.allocateDirect(cloud.dots.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer()
        private var program = 0; private var place = 0; private var light = 0; private var width = 0; private var redAt = 0
        private var pixels = 480; private var before = 0L; private var wokeAt = 0L

        override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
            program = GLES20.glCreateProgram()
            for ((type, code) in listOf(GLES20.GL_VERTEX_SHADER to VERTEX, GLES20.GL_FRAGMENT_SHADER to FRAGMENT)) {
                val s = GLES20.glCreateShader(type)
                GLES20.glShaderSource(s, code); GLES20.glCompileShader(s); GLES20.glAttachShader(program, s)
            }
            GLES20.glLinkProgram(program)
            val ok = IntArray(1); GLES20.glGetProgramiv(program, GLES20.GL_LINK_STATUS, ok, 0)
            if (ok[0] == 0) android.util.Log.e("PuckCloud", "the cloud's program: ${GLES20.glGetProgramInfoLog(program)}")
            place = GLES20.glGetAttribLocation(program, "place"); light = GLES20.glGetAttribLocation(program, "light")
            width = GLES20.glGetUniformLocation(program, "width"); redAt = GLES20.glGetUniformLocation(program, "red")
            GLES20.glClearColor(0f, 0f, 0f, 1f)
            GLES20.glEnable(GLES20.GL_BLEND); GLES20.glBlendFunc(GLES20.GL_ONE, GLES20.GL_ONE)
        }

        override fun onSurfaceChanged(gl: GL10?, w: Int, h: Int) { GLES20.glViewport(0, 0, w, h); pixels = w }

        override fun onDrawFrame(gl: GL10?) {
            val now = System.nanoTime()
            val dt = if (before == 0L) 0.03f else (now - before) / 1e9f
            before = now
            GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
            val s = scene?.let { if (filled >= 0f) it.copy(ring = filled, parts = 0, edge = fillColour) else it } ?: return
            // Every dot starts from Puck at rest and goes from there to what Puck is doing. Opening, as the tile shows
            // it (Portrait, TileFace.SCALE), held a moment while the screen comes up, so that what was tapped is what
            // comes alive: tapped to talk, it grows into the listening ball. Back from dimmed, as the dimmed screen had
            // it, at full size.
            if (wokeAt == 0L) { cloud.wake(Portrait.resting(), if (opening) TileFace.SCALE else 1f); wokeAt = now }
            push.takeIf { it > 0 }?.let { cloud.kick(it); push = 0f }
            cloud.step(dt, if (opening && now - wokeAt < HOLD_NS) Portrait.resting() else s, level)
            data.position(0); data.put(cloud.dots)
            GLES20.glUseProgram(program)
            GLES20.glUniform1f(width, pixels.toFloat())
            GLES20.glUniform1f(redAt, if (red) 1f else 0f)
            data.position(0); GLES20.glVertexAttribPointer(place, 3, GLES20.GL_FLOAT, false, Cloud.FLOATS * 4, data)
            data.position(3); GLES20.glVertexAttribPointer(light, 3, GLES20.GL_FLOAT, false, Cloud.FLOATS * 4, data)
            GLES20.glEnableVertexAttribArray(place); GLES20.glEnableVertexAttribArray(light)
            GLES20.glDrawArrays(GLES20.GL_POINTS, 0, cloud.count)
        }
    }

    private companion object {
        const val HOLD_NS = 160_000_000L   // about as long as the watch takes to fade the screen in
        const val VERTEX = """
            attribute vec3 place; attribute vec3 light; uniform float width; varying vec3 colour;
            void main() { gl_Position = vec4(place.xy, 0.0, 1.0); gl_PointSize = place.z * width; colour = light; }"""
        // A bright core in a soft glow.
        // ...and in blackout mode all of it as red: the three numbers are the top row of Device.RED_ONLY.
        val FRAGMENT = """
            precision mediump float; varying vec3 colour; uniform float red;
            void main() { float d = length(gl_PointCoord - 0.5) * 2.0; float a = max(0.0, 1.0 - d);
                vec3 c = colour * (a * a * 0.75 + smoothstep(0.55, 0.2, d) * 0.5);
                gl_FragColor = vec4(mix(c, vec3(dot(c, vec3(${Device.RED_ONLY[0]}, ${Device.RED_ONLY[1]}, ${Device.RED_ONLY[2]})), 0.0, 0.0), red), 1.0); }"""
    }
}

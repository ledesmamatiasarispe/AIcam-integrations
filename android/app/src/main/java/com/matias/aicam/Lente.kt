package com.matias.aicam

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.opengl.EGL14
import android.opengl.EGLConfig
import android.opengl.EGLExt
import android.opengl.GLES11Ext
import android.opengl.GLES20
import android.opengl.Matrix
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.util.Range
import android.view.OrientationEventListener
import android.view.Surface
import java.nio.ByteBuffer
import java.nio.ByteOrder

const val ANCHO = 1280
const val ALTO = 720
private const val POR_SEGUNDO = 15
private const val PESO = 1_500_000   // bits por segundo: unos 0,7 GB por hora

/**
 * La cámara del teléfono, comprimida en H264. La imagen sale siempre derecha y de 1280 por 720, esté como esté puesto el
 * teléfono: si está parado, quedan franjas negras a los costados.
 */
class Lente(private val ctx: Context, private val adelante: Boolean, private val alInicio: (ByteArray, ByteArray) -> Unit, private val alCuadro: (ByteArray, Boolean, Long) -> Unit, private val alFallar: (String) -> Unit) {

    private val hilo = HandlerThread("lente").apply { start() }
    private val manos = Handler(hilo.looper)
    private var codec: MediaCodec? = null
    private var camara: CameraDevice? = null
    private var textura: SurfaceTexture? = null
    private var entrada: Surface? = null
    private var vista = EGL14.EGL_NO_DISPLAY
    private var contexto = EGL14.EGL_NO_CONTEXT
    private var lienzo = EGL14.EGL_NO_SURFACE
    private var programa = 0
    private var ultimo = 0L
    private var cerrado = false
    private var naturalAcostada = false   // si con el teléfono parado la imagen ya sale más ancha que alta (tablets)
    @Volatile private var giro = 0
    private val cuadrado = ByteBuffer.allocateDirect(32).order(ByteOrder.nativeOrder()).asFloatBuffer().apply { put(floatArrayOf(-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f)); position(0) }

    private val nivel = object : OrientationEventListener(ctx) {
        override fun onOrientationChanged(g: Int) {
            if (g == ORIENTATION_UNKNOWN) return   // apoyado boca arriba: queda como estaba
            val distancia = Math.abs((g - giro + 540) % 360 - 180)
            if (distancia > 60) giro = (g + 45) / 90 * 90 % 360   // con margen, para que no baile en el límite
        }
    }

    fun acostado() = (giro % 180 == 90) != naturalAcostada

    fun abrir() = manos.post { try { preparar() } catch (e: Exception) { fallar(e) } }

    fun pedirClave() = manos.post { try { codec?.setParameters(Bundle().apply { putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0) }) } catch (_: IllegalStateException) {} }

    fun cerrar() {
        manos.post {
            cerrado = true
            nivel.disable()
            try { camara?.close() } catch (_: Exception) {}
            try { codec?.stop() } catch (_: Exception) {}
            codec?.release()
            textura?.release()
            if (vista != EGL14.EGL_NO_DISPLAY) {
                EGL14.eglMakeCurrent(vista, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
                EGL14.eglDestroySurface(vista, lienzo)
                EGL14.eglDestroyContext(vista, contexto)
                EGL14.eglReleaseThread()
            }
            entrada?.release()
            hilo.quitSafely()
        }
        hilo.join(3000)
    }

    private fun fallar(e: Exception) { if (!cerrado) alFallar(e.message ?: e.javaClass.simpleName) }

    @SuppressLint("MissingPermission")   // el permiso se pide antes de prender el servicio
    private fun preparar() {
        val c = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
        codec = c
        c.setCallback(object : MediaCodec.Callback() {
            override fun onInputBufferAvailable(m: MediaCodec, i: Int) {}
            override fun onOutputBufferAvailable(m: MediaCodec, i: Int, info: MediaCodec.BufferInfo) {
                if (cerrado) return
                try {
                    if (info.size > 0 && info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG == 0) {
                        val b = ByteArray(info.size)
                        m.getOutputBuffer(i)!!.apply { position(info.offset) }.get(b)
                        alCuadro(b, info.flags and MediaCodec.BUFFER_FLAG_KEY_FRAME != 0, info.presentationTimeUs)
                    }
                    m.releaseOutputBuffer(i, false)
                } catch (e: IllegalStateException) { fallar(e) }
            }
            override fun onError(m: MediaCodec, e: MediaCodec.CodecException) = fallar(e)
            override fun onOutputFormatChanged(m: MediaCodec, f: MediaFormat) {
                fun datos(k: String) = f.getByteBuffer(k)!!.let { b -> ByteArray(b.remaining()).also { b.get(it) } }
                alInicio(Flv.partes(datos("csd-0"))[0], Flv.partes(datos("csd-1"))[0])
            }
        }, manos)
        c.configure(MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, ANCHO, ALTO).apply {
            setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
            setInteger(MediaFormat.KEY_BIT_RATE, PESO)
            setInteger(MediaFormat.KEY_FRAME_RATE, POR_SEGUNDO)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2)
        }, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        entrada = c.createInputSurface()
        dibujo(entrada!!)
        c.start()

        val m = ctx.getSystemService(CameraManager::class.java)
        val cual = if (adelante) CameraCharacteristics.LENS_FACING_FRONT else CameraCharacteristics.LENS_FACING_BACK
        val id = m.cameraIdList.firstOrNull { m.getCameraCharacteristics(it).get(CameraCharacteristics.LENS_FACING) == cual } ?: error("este teléfono no tiene esa cámara")
        val datos = m.getCameraCharacteristics(id)
        naturalAcostada = datos.get(CameraCharacteristics.SENSOR_ORIENTATION)!! % 180 == 0
        val rango = datos.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES)?.filter { it.upper in POR_SEGUNDO..30 }?.minByOrNull { it.upper * 100 + it.lower }
        nivel.enable()
        m.openCamera(id, object : CameraDevice.StateCallback() {
            override fun onOpened(d: CameraDevice) {
                camara = d
                if (cerrado) return d.close()
                try { filmar(d, rango) } catch (e: Exception) { fallar(e) }
            }
            override fun onDisconnected(d: CameraDevice) { d.close(); if (!cerrado) alFallar("otra aplicación está usando la cámara") }
            override fun onError(d: CameraDevice, n: Int) { d.close(); if (!cerrado) alFallar("la cámara del teléfono dio el error $n") }
        }, manos)
    }

    @Suppress("DEPRECATION")   // la forma nueva recién está desde Android 9 y no agrega nada acá
    private fun filmar(d: CameraDevice, rango: Range<Int>?) {
        val s = Surface(textura)
        d.createCaptureSession(listOf(s), object : CameraCaptureSession.StateCallback() {
            override fun onConfigured(sesion: CameraCaptureSession) {
                if (cerrado) return
                try {
                    sesion.setRepeatingRequest(d.createCaptureRequest(CameraDevice.TEMPLATE_RECORD).apply {
                        addTarget(s)
                        rango?.let { set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, it) }
                    }.build(), null, manos)
                } catch (e: Exception) { fallar(e) }
            }
            override fun onConfigureFailed(sesion: CameraCaptureSession) = alFallar("la cámara del teléfono no aceptó la configuración")
        }, manos)
    }

    /** Un lienzo de OpenGL que termina en el compresor: es la forma de girar la imagen sin gastar procesador. */
    private fun dibujo(destino: Surface) {
        vista = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
        check(EGL14.eglInitialize(vista, IntArray(1), 0, IntArray(1), 0)) { "no anda OpenGL" }
        val hay = arrayOfNulls<EGLConfig>(1)
        EGL14.eglChooseConfig(vista, intArrayOf(EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8, EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT,
            EGLExt.EGL_RECORDABLE_ANDROID, 1, EGL14.EGL_NONE), 0, hay, 0, 1, IntArray(1), 0)
        contexto = EGL14.eglCreateContext(vista, hay[0], EGL14.EGL_NO_CONTEXT, intArrayOf(EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE), 0)
        lienzo = EGL14.eglCreateWindowSurface(vista, hay[0], destino, intArrayOf(EGL14.EGL_NONE), 0)
        check(EGL14.eglMakeCurrent(vista, lienzo, lienzo, contexto)) { "no anda OpenGL" }
        fun parte(tipo: Int, codigo: String) = GLES20.glCreateShader(tipo).also { GLES20.glShaderSource(it, codigo); GLES20.glCompileShader(it); GLES20.glAttachShader(programa, it) }
        programa = GLES20.glCreateProgram()
        parte(GLES20.GL_VERTEX_SHADER, "attribute vec4 p; uniform mat4 m; uniform mat4 t; varying vec2 c; void main() { gl_Position = m * p; c = (t * vec4(p.xy * .5 + .5, 0., 1.)).xy; }")
        parte(GLES20.GL_FRAGMENT_SHADER, "#extension GL_OES_EGL_image_external : require\nprecision mediump float; uniform samplerExternalOES s; varying vec2 c; void main() { gl_FragColor = texture2D(s, c); }")
        GLES20.glLinkProgram(programa)
        val bien = IntArray(1)
        GLES20.glGetProgramiv(programa, GLES20.GL_LINK_STATUS, bien, 0)
        check(bien[0] != 0) { "no anda OpenGL" }
        val n = IntArray(1)
        GLES20.glGenTextures(1, n, 0)
        GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, n[0])
        GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
        GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
        GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
        textura = SurfaceTexture(n[0]).apply {
            setDefaultBufferSize(ANCHO, ALTO)
            setOnFrameAvailableListener({ if (!cerrado) try { dibujar(it) } catch (e: Exception) { fallar(e) } }, manos)
        }
    }

    private fun dibujar(t: SurfaceTexture) {
        t.updateTexImage()
        val ahora = System.nanoTime()
        if (ahora - ultimo < 900_000_000L / POR_SEGUNDO) return
        ultimo = ahora
        val de = FloatArray(16).also { t.getTransformMatrix(it) }
        val m = colocar(naturalAcostada, giro, adelante)
        GLES20.glViewport(0, 0, ANCHO, ALTO)
        GLES20.glClearColor(0f, 0f, 0f, 1f)
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
        GLES20.glUseProgram(programa)
        GLES20.glUniformMatrix4fv(GLES20.glGetUniformLocation(programa, "m"), 1, false, m, 0)
        GLES20.glUniformMatrix4fv(GLES20.glGetUniformLocation(programa, "t"), 1, false, de, 0)
        val p = GLES20.glGetAttribLocation(programa, "p")
        GLES20.glEnableVertexAttribArray(p)
        GLES20.glVertexAttribPointer(p, 2, GLES20.GL_FLOAT, false, 0, cuadrado)
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
        EGLExt.eglPresentationTimeANDROID(vista, lienzo, ahora)
        EGL14.eglSwapBuffers(vista, lienzo)
    }

    /** Android entrega la imagen derecha para el teléfono parado, y la de adelante como en un espejo. Acá se endereza según cómo está puesto, y se saca el espejo. */
    private fun colocar(naturalAcostada: Boolean, giro: Int, espejo: Boolean): FloatArray {
        val (w, h) = if (naturalAcostada) 16f to 9f else 9f to 16f
        val (ancho, alto) = if (giro % 180 == 90) h to w else w to h
        val k = minOf(16 / ancho, 9 / alto)
        return FloatArray(16).also {
            Matrix.setIdentityM(it, 0)
            Matrix.scaleM(it, 0, (if (espejo) -k else k) / 16, k / 9, 1f)
            Matrix.rotateM(it, 0, -giro.toFloat(), 0f, 0f, 1f)
            Matrix.scaleM(it, 0, w, h, 1f)
        }
    }
}

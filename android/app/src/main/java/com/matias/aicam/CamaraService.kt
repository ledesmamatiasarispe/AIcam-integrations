package com.matias.aicam

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaRecorder
import android.net.wifi.WifiManager
import android.os.Build
import android.os.PowerManager
import android.webkit.CookieManager
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** Mantiene este teléfono como cámara, también con la pantalla apagada: filma, comprime y manda. Si se corta, reintenta solo. */
class CamaraService : Service() {

    /** Un pedazo listo para mandar. Los microsegundos son del mismo reloj para el video y el sonido. */
    private class Pedazo(val datos: ByteArray, val us: Long, val video: Boolean, val clave: Boolean)

    private val cola = LinkedBlockingQueue<Pedazo>()
    @Volatile private var sigue = false
    @Volatile private var inicioVideo: ByteArray? = null
    @Volatile private var inicioSonido: ByteArray? = null
    @Volatile private var esperaClave = true   // después de perder algo, no sirve nada hasta un cuadro entero
    @Volatile private var problema: String? = null
    @Volatile private var escribiendo = 0L
    @Volatile private var conexion: HttpURLConnection? = null
    private var conSonido = false
    private var lente: Lente? = null
    private var despierto: PowerManager.WakeLock? = null
    private var wifi: WifiManager.WifiLock? = null

    override fun onBind(i: Intent?) = null

    override fun onStartCommand(i: Intent?, f: Int, id: Int): Int {
        if (i?.action == PARAR) { parar(); return START_NOT_STICKY }
        if (sigue) return START_NOT_STICKY
        conSonido = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        try {
            val tipo = if (Build.VERSION.SDK_INT < 30) 0 else ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA or if (conSonido) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0
            if (tipo == 0) startForeground(NOTA, nota("Conectando.")) else startForeground(NOTA, nota("Conectando."), tipo)
        } catch (e: Exception) {   // Android no deja prender la cámara si la aplicación no está a la vista
            estado = "Android no dejó usar la cámara. Volvé a probar con la aplicación abierta."
            stopSelf()
            return START_NOT_STICKY
        }
        sigue = true; activo = true
        getSharedPreferences("ajustes", MODE_PRIVATE).edit().putBoolean("camara", true).apply()
        prenderLuces()
        thread(name = "filmar") { filmar() }
        if (conSonido) thread(name = "escuchar") { escuchar() }
        thread(name = "mandar") { mandar() }
        thread(name = "vigilar") { vigilar() }
        return START_NOT_STICKY
    }

    @SuppressLint("WakelockTimeout")   // dura lo que dure la cámara prendida, a propósito
    private fun prenderLuces() {
        despierto = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "aicam:camara").apply { acquire() }
        @Suppress("DEPRECATION")
        wifi = getSystemService(WifiManager::class.java).createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "aicam:camara").apply { acquire() }
    }

    private fun parar() {
        val estaba = sigue
        getSharedPreferences("ajustes", MODE_PRIVATE).edit().putBoolean("camara", false).apply()
        soltar()
        if (estaba) thread {   // que la PC sepa que fue a propósito y no lo tome como una falla
            for (n in 1..3) { if (try { pedir("apagar").first == 200 } catch (_: Exception) { false }) break; Thread.sleep(3000) }
        }
        estado = "Apagada."
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun soltar() {
        sigue = false; activo = false
        thread { conexion?.disconnect() }
        despierto?.run { if (isHeld) release() }
        wifi?.run { if (isHeld) release() }
    }

    override fun onDestroy() { soltar(); super.onDestroy() }

    // ---- filmar y escuchar

    private fun filmar() {
        val adelante = getSharedPreferences("ajustes", MODE_PRIVATE).getBoolean("adelante", false)
        while (sigue) {
            var fallo: String? = null
            val l = Lente(this, adelante, { sps, pps -> inicioVideo = Flv.inicioVideo(sps, pps) }, { b, clave, us -> poner(Pedazo(b, us, true, clave)) }, { fallo = it })
            lente = l
            l.abrir()
            while (sigue && fallo == null) { acostado = l.acostado(); Thread.sleep(500) }
            l.cerrar()
            if (sigue) { problema = "Hay un problema con la cámara: $fallo. Reintento solo."; decir(problema!!); dormir(10) }
        }
    }

    @SuppressLint("MissingPermission")
    private fun escuchar() {
        while (sigue) {
            var mic: AudioRecord? = null
            var c: MediaCodec? = null
            try {
                mic = AudioRecord(MediaRecorder.AudioSource.CAMCORDER, RITMO, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, RITMO * 2)
                c = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_AAC)
                c.configure(MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_AAC, RITMO, 1).apply {
                    setInteger(MediaFormat.KEY_AAC_PROFILE, MediaCodecInfo.CodecProfileLevel.AACObjectLC)
                    setInteger(MediaFormat.KEY_BIT_RATE, 32_000)
                    setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 4096)
                }, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
                c.start(); mic.startRecording()
                val info = MediaCodec.BufferInfo()
                val b = ByteArray(2048)   // 1024 muestras: justo un cuadro de AAC
                while (sigue) {
                    val n = mic.read(b, 0, b.size)
                    if (n < 0) throw IOException("micrófono: $n")
                    val e = c.dequeueInputBuffer(100_000)
                    if (e >= 0) {
                        c.getInputBuffer(e)!!.put(b, 0, n)
                        c.queueInputBuffer(e, 0, n, System.nanoTime() / 1000 - n * 500_000L / RITMO, 0)
                    }
                    while (true) {
                        val s = c.dequeueOutputBuffer(info, 0)
                        if (s == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                            inicioSonido = c.outputFormat.getByteBuffer("csd-0")!!.let { x -> ByteArray(x.remaining()).also { x.get(it) } }.let(Flv::inicioSonido)
                        } else if (s >= 0) {
                            if (info.size > 0 && info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG == 0) {
                                val d = ByteArray(info.size)
                                c.getOutputBuffer(s)!!.apply { position(info.offset) }.get(d)
                                poner(Pedazo(d, info.presentationTimeUs, false, false))
                            }
                            c.releaseOutputBuffer(s, false)
                        } else break
                    }
                }
            } catch (e: Exception) {
                if (sigue) dormir(10)   // sin sonido igual sirve: sigue el video y se reintenta
            } finally {
                try { mic?.release() } catch (_: Exception) {}
                try { c?.release() } catch (_: Exception) {}
            }
        }
    }

    /** Si la red no da abasto se tira lo atrasado: una cámara tiene que mostrar lo de ahora. */
    private fun poner(p: Pedazo) {
        if (cola.size > 150) { cola.clear(); esperaClave = true; lente?.pedirClave() }
        cola.offer(p)
    }

    // ---- mandar

    private fun abrir(ruta: String) = (URL(BuildConfig.SERVIDOR + ruta).openConnection() as HttpURLConnection).apply {
        instanceFollowRedirects = false; useCaches = false; connectTimeout = 15_000; readTimeout = 15_000
        CookieManager.getInstance().getCookie(BuildConfig.SERVIDOR)?.let { setRequestProperty("Cookie", it) }
    }

    private fun pedir(accion: String): Pair<Int, String> {
        val c = abrir("telefono")
        try {
            c.requestMethod = "POST"; c.doOutput = true
            c.setRequestProperty("Content-Type", "application/x-www-form-urlencoded")
            c.outputStream.use { it.write("accion=$accion".toByteArray()) }
            return c.responseCode to if (c.responseCode == 200) JSONObject(c.inputStream.bufferedReader().readText()).getString("camara") else ""
        } finally { c.disconnect() }
    }

    private fun mandar() {
        var espera = 2
        while (sigue) {
            val empezo = System.currentTimeMillis()
            try {
                val (codigo, nombre) = pedir("prender")
                when (codigo) {
                    200 -> { camara = nombre; transmitir() }
                    401 -> decir("Se cerró tu sesión. Volvé atrás e ingresá de nuevo.")
                    403 -> decir("Tu usuario puede mirar, pero no agregar cámaras.")
                    404 -> decir("La PC de las cámaras no tiene lugar para un teléfono.")
                    else -> decir("La PC de las cámaras contestó con el error $codigo. Reintento solo.")
                }
            } catch (e: Exception) {
                if (sigue && problema == null) decir("Se cortó la conexión. Reintento solo.")
            }
            conectado = false
            espera = if (System.currentTimeMillis() - empezo > 60_000) 2 else minOf(espera * 2, 30)
            dormir(espera)
        }
    }

    private fun transmitir() {
        val c = abrir("telefono/video")
        conexion = c
        try {
            c.requestMethod = "POST"; c.doOutput = true
            c.setRequestProperty("Content-Type", "video/x-flv")
            c.setChunkedStreamingMode(16384)
            escribiendo = System.currentTimeMillis()
            val sale = c.outputStream
            fun va(b: ByteArray) { escribiendo = System.currentTimeMillis(); sale.write(b); sale.flush(); escribiendo = 0 }
            while (sigue && (inicioVideo == null || conSonido && inicioSonido == null && System.currentTimeMillis() - escribiendo < 5000)) Thread.sleep(100)
            val video = inicioVideo ?: return
            val sonido = inicioSonido
            va(Flv.cabecera(sonido != null)); va(video); sonido?.let(::va)
            cola.clear(); esperaClave = true; lente?.pedirClave()
            var cero = 0L
            while (sigue) {
                val p = cola.poll(10, TimeUnit.SECONDS) ?: throw IOException("la cámara no da imagen")
                if (esperaClave) { if (!p.clave) continue; esperaClave = false; if (cero == 0L) cero = p.us }
                if (!p.video && sonido == null) continue
                val ms = ((p.us - cero) / 1000).coerceAtLeast(0).toInt()
                va(if (p.video) Flv.video(p.datos, p.clave, ms) else Flv.sonido(p.datos, ms))
                conectado = true
                if (inicioVideo !== video) return   // la cámara se reinició: hay que empezar de nuevo
            }
        } finally { escribiendo = 0; conexion = null; c.disconnect() }
    }

    /** Corta un envío trabado, y le pregunta a la PC si de verdad le llega la imagen: es lo que importa, no que acá parezca que anda. */
    private fun vigilar() {
        var vuelta = 0
        while (sigue) {
            dormir(3)
            if (escribiendo.let { it != 0L && System.currentTimeMillis() - it > 15_000 }) try { conexion?.disconnect() } catch (_: Exception) {}
            if (!conectado || vuelta++ % 5 != 0) continue
            try {
                val c = abrir("datos")
                val d = try { if (c.responseCode == 200) JSONObject(c.inputStream.bufferedReader().readText()).getJSONObject("camaras").getJSONObject(camara) else null } finally { c.disconnect() }
                if (d != null && conectado) {
                    problema = null
                    decir(if (d.getBoolean("bien") && d.getBoolean("graba")) "Funcionando. A la PC le llega la imagen y la está grabando." else "Conectada. Esperando que la PC reciba la imagen.")
                }
            } catch (_: Exception) {}
        }
    }

    private fun dormir(segundos: Int) { var n = segundos * 5; while (sigue && n-- > 0) Thread.sleep(200) }

    // ---- lo que se cuenta

    private fun decir(t: String) {
        if (!sigue || t == estado) return
        estado = t
        getSystemService(NotificationManager::class.java).notify(NOTA, nota(t))
    }

    private fun nota(t: String): Notification {
        getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel(CANAL, "Este teléfono es una cámara", NotificationManager.IMPORTANCE_LOW))
        val abrir = PendingIntent.getActivity(this, 1, Intent(this, CamaraActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val parar = PendingIntent.getService(this, 2, Intent(this, CamaraService::class.java).setAction(PARAR), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CANAL).setSmallIcon(android.R.drawable.presence_video_online).setContentTitle("Este teléfono está transmitiendo").setContentText(t)
            .setStyle(Notification.BigTextStyle().bigText(t)).setContentIntent(abrir).setOngoing(true)
            .addAction(Notification.Action.Builder(null, "Dejar de transmitir", parar).build()).build()
    }

    companion object {
        const val PARAR = "parar"
        private const val CANAL = "camara"
        private const val NOTA = 7
        private const val RITMO = 16_000
        @Volatile var activo = false; private set
        @Volatile var estado = "Apagada."; private set
        @Volatile var acostado = true; private set
        @Volatile private var conectado = false
        @Volatile private var camara = ""

        fun prender(ctx: Context) { estado = "Conectando."; ctx.startForegroundService(Intent(ctx, CamaraService::class.java)) }

        /** Si quedó prendida y el teléfono se reinició, se prende de nuevo al abrir la aplicación: Android no permite hacerlo antes. */
        fun retomar(ctx: Context) {
            if (!activo && ctx.getSharedPreferences("ajustes", MODE_PRIVATE).getBoolean("camara", false) && ctx.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) prender(ctx)
        }
    }
}

package com.matias.aicam

import android.Manifest
import android.annotation.SuppressLint
import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.view.View
import android.webkit.CookieManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

internal fun Context.ajustes() = getSharedPreferences("ajustes", Context.MODE_PRIVATE)

/** Con la misma sesión que las páginas. ruta: empieza con barra. */
internal fun abrir(ruta: String) = (URL(BuildConfig.SERVIDOR.trimEnd('/') + ruta).openConnection() as HttpURLConnection).apply {
    instanceFollowRedirects = false; useCaches = false; connectTimeout = 15_000
    readTimeout = 75_000   // el servidor contesta cuando hay algo, o a los 55 segundos
    CookieManager.getInstance().getCookie(BuildConfig.SERVIDOR)?.let { setRequestProperty("Cookie", it) }
}

/** Queda conectada a la PC de las cámaras y muestra los avisos apenas salen, también con la aplicación cerrada. */
class AvisosService : Service() {
    private val turno = Object()
    @Volatile private var sigue = false
    @Volatile private var conexion: HttpURLConnection? = null
    @Volatile private var contacto = 0L   // cuándo contestó la PC por última vez
    private var red: Network? = null
    private var corte = 0L   // desde cuándo no contesta, habiendo internet
    private var avisado = false   // que no contesta

    private val redes = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(n: Network) { val otra = red != null && red != n; red = n; if (otra) cortar() else despertar() }   // la conexión vieja quedó en la otra red
    }

    override fun onBind(i: Intent?) = null

    override fun onStartCommand(i: Intent?, f: Int, id: Int): Int {
        try {
            startForeground(NOTA, nota())
        } catch (e: Exception) {   // Android no la dejó empezar desde atrás: se prende al abrir la aplicación
            stopSelf()
            return START_NOT_STICKY
        }
        if (!prendidos(this)) { stopForeground(STOP_FOREGROUND_REMOVE); stopSelf(); return START_NOT_STICKY }
        // con el teléfono dormido el hilo puede quedar frenado: cada tanto Android lo despierta y pasa por acá
        getSystemService(AlarmManager::class.java).setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + 10 * 60_000, reloj())
        if (!sigue) {
            sigue = true; activo = true
            contacto = SystemClock.elapsedRealtime()
            getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(redes)
            thread(name = "avisos") { escuchar() }
        } else if (i?.action == "ya" || sinSesion || SystemClock.elapsedRealtime() - contacto > 120_000) cortar()
        Casa.mirar(this) { cortar() }   // si llegó o se fue, se lo dice enseguida
        return START_STICKY
    }

    private fun reloj() = PendingIntent.getForegroundService(this, 5, Intent(this, AvisosService::class.java), PendingIntent.FLAG_IMMUTABLE)

    override fun onDestroy() {
        if (sigue) try { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(redes) } catch (_: Exception) {}
        Casa.parar(this)
        sigue = false; activo = false
        if (!prendidos(this)) getSystemService(AlarmManager::class.java).cancel(reloj())
        cortar()
        super.onDestroy()
    }

    private fun cortar() { val c = conexion; thread { try { c?.disconnect() } catch (_: Exception) {} }; despertar() }
    private fun despertar() = synchronized(turno) { turno.notifyAll() }
    private fun dormir(ms: Long) = synchronized(turno) { if (sigue) turno.wait(ms) }

    private fun escuchar() {
        val despierto = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "aicam:avisos").apply { setReferenceCounted(false) }
        var espera = 2_000L
        while (sigue) {
            var c: HttpURLConnection? = null
            try {
                val n = ajustes().getLong("aviso", -1)
                c = abrir("/avisos/nuevos" + if (n >= 0) "?n=$n" else "")
                Casa.dice(this)?.let { c.setRequestProperty("X-AIcam-Casa", it) }
                conexion = c
                val codigo = c.responseCode
                despierto.acquire(20_000)
                when (codigo) {
                    200 -> {
                        val d = JSONObject(c.inputStream.bufferedReader().use { it.readText() })
                        c.headerFields["Set-Cookie"]?.forEach { CookieManager.getInstance().setCookie(BuildConfig.SERVIDOR, it) }   // así la sesión no se vence aunque no se abra la aplicación
                        val avisos = d.getJSONArray("avisos")
                        for (k in 0 until avisos.length()) mostrar(avisos.getJSONObject(k))
                        ajustes().edit().putLong("aviso", d.getLong("hasta")).commit()   // después de mostrarlos: mejor repetido que perdido
                        contesto()
                        espera = 2_000
                        try { Copias.guardar(this, d.optString("perfil")) } catch (_: Exception) {}   // en la próxima vuelta se intenta de nuevo
                    }
                    401 -> {
                        contacto = SystemClock.elapsedRealtime()
                        if (!sinSesion) { sinSesion = true; suelto("Los avisos están frenados", "Se cerró tu sesión. Abrí AIcam e ingresá de nuevo para que vuelvan a llegar.") }
                        decir("Frenados: se cerró tu sesión. Ingresá de nuevo en la aplicación.")
                        dormir(5 * 60_000)
                    }
                    else -> throw java.io.IOException("código $codigo")
                }
            } catch (e: Exception) {
                try { c?.disconnect() } catch (_: Exception) {}
                if (!sigue) break
                fallo()
                dormir(espera)
                espera = minOf(espera * 2, 60_000)
            } finally { conexion = null; if (despierto.isHeld) despierto.release() }
        }
    }

    private fun contesto() {
        contacto = SystemClock.elapsedRealtime()
        sinSesion = false; corte = 0
        if (avisado) { avisado = false; suelto("Volvió la conexión con las cámaras", "Los avisos llegan de nuevo.") }
        decir("Prendidos y conectados.")
    }

    /** Si el teléfono tiene internet y la PC no contesta por 5 minutos, eso también es un aviso. */
    private fun fallo() {
        val cm = getSystemService(ConnectivityManager::class.java)
        val hay = cm.getNetworkCapabilities(cm.activeNetwork)?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true
        val ahora = SystemClock.elapsedRealtime()
        if (!hay) { corte = 0; return decir("Sin internet en el teléfono. Se reconecta solo.") }
        if (corte == 0L) corte = ahora
        decir("La PC de las cámaras no contesta. Se reintenta solo.")
        if (ahora - corte > 5 * 60_000 && !avisado) {
            avisado = true
            suelto("No hay conexión con las cámaras", "Hace 5 minutos que la PC de las cámaras no contesta. Puede estar apagada o sin internet. Mientras tanto no llegan avisos.")
        }
    }

    // ---- lo que se muestra

    private fun mostrar(a: JSONObject) {
        val nivel = a.getString("nivel"); val ir = a.getString("ir"); val titulo = a.getString("titulo"); val texto = a.getString("texto")
        val marca = if (ir.startsWith("/historial/ver")) ir else titulo   // el que se repite reemplaza al anterior, y vuelve a sonar
        val b = Notification.Builder(this, canal(this, nivel)).setSmallIcon(android.R.drawable.ic_dialog_alert).setContentTitle(titulo).setContentText(texto)
            .setStyle(Notification.BigTextStyle().bigText(texto)).setWhen((a.getDouble("hora") * 1000).toLong()).setShowWhen(true).setAutoCancel(true).setContentIntent(ira(this, ir))
            .setGroup(marca)   // cada uno suelto: si Android los junta, esconde el botón y el toque abre la portada
        if (nivel == "confirmar" && ir.startsWith("/historial/ver")) {
            val si = Intent(this, ConfirmarAviso::class.java).setData(Uri.parse("aicam:$ir"))
            b.addAction(Notification.Action.Builder(null, "Confirmar que lo vi", PendingIntent.getBroadcast(this, 0, si, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)).build())
        }
        getSystemService(NotificationManager::class.java).notify(marca, AVISO, b.build())
    }

    private fun suelto(titulo: String, texto: String) = suelto(this, "conexion", titulo, texto)

    private fun decir(t: String) {
        if (!sigue || t == estado) return
        estado = t
        getSystemService(NotificationManager::class.java).notify(NOTA, nota())
    }

    private fun nota(): Notification {
        getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel("escucha", "Conexión para recibir avisos", NotificationManager.IMPORTANCE_MIN))
        return Notification.Builder(this, "escucha").setSmallIcon(android.R.drawable.stat_notify_sync_noanim).setContentTitle("Avisos de las cámaras").setContentText(estado)
            .setContentIntent(PendingIntent.getActivity(this, 6, Intent(this, AvisosActivity::class.java), PendingIntent.FLAG_IMMUTABLE)).setOngoing(true).build()
    }

    companion object {
        private const val NOTA = 8
        const val AVISO = 20
        @Volatile var activo = false; private set
        @Volatile var sinSesion = false; private set
        @Volatile var estado = "Conectando."; private set

        fun prendidos(ctx: Context) = ctx.ajustes().getBoolean("avisos", false)

        fun prender(ctx: Context) {
            ctx.ajustes().edit().putBoolean("avisos", true).apply()
            retomar(ctx)
        }

        fun apagar(ctx: Context) {
            ctx.ajustes().edit().putBoolean("avisos", false).remove("aviso").apply()   // al volver a prenderlos no llegan los viejos
            ctx.stopService(Intent(ctx, AvisosService::class.java))
            estado = "Conectando."
        }

        fun retomar(ctx: Context) {
            if (prendidos(ctx)) try { ctx.startForegroundService(Intent(ctx, AvisosService::class.java)) } catch (_: Exception) {}   // desde atrás Android a veces no deja
        }

        /** Cambió algo que la PC tiene que saber ya. */
        fun actualizar(ctx: Context) {
            if (prendidos(ctx)) try { ctx.startForegroundService(Intent(ctx, AvisosService::class.java).setAction("ya")) } catch (_: Exception) {}
        }

        fun ira(ctx: Context, ir: String): PendingIntent = PendingIntent.getActivity(ctx, 0,
            Intent(ctx, MainActivity::class.java).setData(Uri.parse("aicam:$ir")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        /** Uno por nivel: Android deja elegir el sonido de cada uno. */
        fun canal(ctx: Context, nivel: String): String {
            val (nombre, cuanto) = when (nivel) {
                "silencioso" -> "Avisos silenciosos" to NotificationManager.IMPORTANCE_LOW
                "normal" -> "Avisos normales" to NotificationManager.IMPORTANCE_DEFAULT
                "confirmar" -> "Avisos con confirmación" to NotificationManager.IMPORTANCE_HIGH
                else -> "Avisos fuertes" to NotificationManager.IMPORTANCE_HIGH
            }
            val id = if (nivel in listOf("silencioso", "normal", "confirmar")) "aviso-$nivel" else "aviso-fuerte"
            ctx.getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel(id, nombre, cuanto).apply {
                if (cuanto == NotificationManager.IMPORTANCE_HIGH) { enableVibration(true); vibrationPattern = longArrayOf(0, 500, 200, 500, 200, 500) }
            })
            return id
        }

        fun suelto(ctx: Context, marca: String, titulo: String, texto: String) = ctx.getSystemService(NotificationManager::class.java).notify(marca, AVISO,
            Notification.Builder(ctx, canal(ctx, "normal")).setSmallIcon(android.R.drawable.ic_dialog_alert).setContentTitle(titulo).setContentText(texto)
                .setStyle(Notification.BigTextStyle().bigText(texto)).setAutoCancel(true).setContentIntent(ira(ctx, "/")).build())
    }
}

/** Al prender el teléfono, y después de que la aplicación se actualiza. */
class Arranque : BroadcastReceiver() {
    override fun onReceive(ctx: Context, i: Intent) {
        if (i.action == Intent.ACTION_BOOT_COMPLETED || i.action == Intent.ACTION_MY_PACKAGE_REPLACED) AvisosService.retomar(ctx)
    }
}

/** El botón Confirmar de la notificación. */
class ConfirmarAviso : BroadcastReceiver() {
    override fun onReceive(ctx: Context, i: Intent) {
        val ir = i.data?.encodedSchemeSpecificPart ?: return
        val fin = goAsync()
        thread {
            val codigo = try {
                val c = abrir(ir)
                try {
                    c.readTimeout = 8_000; c.connectTimeout = 8_000   // Android le da pocos segundos
                    c.requestMethod = "POST"; c.doOutput = true
                    c.setRequestProperty("Content-Type", "application/x-www-form-urlencoded")
                    c.outputStream.use { it.write("accion=confirmar".toByteArray()) }
                    c.responseCode
                } finally { c.disconnect() }
            } catch (_: Exception) { 0 }
            if (codigo == 303) ctx.getSystemService(NotificationManager::class.java).cancel(ir, AvisosService.AVISO)
            else AvisosService.suelto(ctx, "confirmar", "No se pudo confirmar", if (codigo == 403) "Tu usuario puede mirar, pero no confirmar avisos." else "No contestó la PC de las cámaras. Probá de nuevo, o abrí el aviso y confirmalo ahí.")
            fin.finish()
        }
    }
}

/** La pantalla «Avisos en este aparato» de la aplicación. */
class AvisosActivity : ComponentActivity() {
    private lateinit var estado: TextView
    private lateinit var boton: Button
    private lateinit var bateria: LinearLayout
    private val reloj = Handler(Looper.getMainLooper())
    private val mirar = object : Runnable { override fun run() { mostrar(); reloj.postDelayed(this, 1000) } }

    private val permiso = registerForActivityResult(ActivityResultContracts.RequestPermission()) { si ->
        if (si) empezar()
        else if (Build.VERSION.SDK_INT >= 33 && !shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS)) notificaciones()   // ya no pregunta más: se cambia ahí
    }

    private fun prender() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) permiso.launch(Manifest.permission.POST_NOTIFICATIONS) else empezar()
    }

    private fun empezar() {
        AvisosService.prender(this)
        mostrar()
        if (!conBateria()) pedirBateria()
    }

    private fun conBateria() = getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)

    @SuppressLint("BatteryLife")   // sin esto, con el teléfono quieto un rato Android corta la conexión y los avisos llegan tarde
    private fun pedirBateria() = startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))

    private fun notificaciones() = startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName))

    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        title = "Avisos en este teléfono"
        fun texto(t: String, tam: Float = 18f) = TextView(this).apply { text = t; textSize = tam; setTextColor(getColor(R.color.texto)); setPadding(0, 0, 0, 32) }
        fun tocar(t: String, que: () -> Unit) = Button(this).apply { text = t; isAllCaps = false; textSize = 18f; setOnClickListener { que() } }
        estado = texto("").apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        boton = tocar("") { if (AvisosService.prendidos(this)) { AvisosService.apagar(this); mostrar() } else prender() }
        bateria = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 48, 0, 0)
            addView(texto("Falta un permiso: que Android no corte la conexión para ahorrar batería. Sin eso, los avisos pueden llegar tarde."))
            addView(tocar("Dar ese permiso") { pedirBateria() })
        }
        setContentView(ScrollView(this).apply {
            fitsSystemWindows = true
            setBackgroundColor(getColor(R.color.fondo))
            addView(LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(48, 48, 48, 48)
                addView(texto("Avisos en este teléfono", 26f).apply { isAccessibilityHeading = true })
                addView(estado); addView(boton); addView(bateria)
                addView(texto("Cómo funciona", 22f).apply { isAccessibilityHeading = true; setPadding(0, 48, 0, 16) })
                addView(texto("Los avisos llegan directo de la PC de las cámaras, aunque la aplicación esté cerrada. Al tocar uno se abre la detección."))
                addView(texto("Queda una notificación fija mientras están prendidos, y gasta un poco más de batería."))
                addView(texto("Si la PC de las cámaras deja de contestar por 5 minutos, también te avisa."))
                addView(texto("Para probar: Ajustes, Avisos y horarios, Mandar un aviso de prueba."))
                addView(tocar("Elegir el sonido de cada nivel") { notificaciones() })
            })
        })
        if (b == null && intent.getBooleanExtra("prender", false)) prender()
    }

    override fun onResume() { super.onResume(); AvisosService.retomar(this); mirar.run() }
    override fun onPause() { super.onPause(); reloj.removeCallbacks(mirar) }

    /** Cambia el texto solo si es otro: así el lector de pantalla no repite. */
    private fun poner(v: TextView, t: String) { if (v.text.toString() != t) v.text = t }

    private fun mostrar() {
        val si = AvisosService.prendidos(this)
        val tapados = si && !getSystemService(NotificationManager::class.java).areNotificationsEnabled()
        poner(estado, if (!si) "Apagados en este teléfono." else if (tapados) "Android tiene bloqueadas las notificaciones de AIcam: no vas a ver los avisos. Se cambian en el último botón de esta pantalla." else AvisosService.estado)
        poner(boton, if (si) "Apagar los avisos en este teléfono" else "Prender los avisos en este teléfono")
        bateria.visibility = if (si && !conBateria()) View.VISIBLE else View.GONE
    }
}

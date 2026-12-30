package com.matias.aicam

import android.Manifest
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.concurrent.thread

/** Si este teléfono está cerca de la casa. El lugar se guarda solo acá: a la PC le llega «si», «no» o «no se». */
object Casa {
    private const val CERCA = 150f
    private const val LEJOS = 250f
    private const val VALE = 40 * 60_000L   // sin ubicación nueva por este rato, no se sabe
    @Volatile private var cerca: Boolean? = null
    @Volatile private var hora = 0L
    private var afuera = 0   // lecturas seguidas de que está lejos: una sola puede ser un error
    private var oyente: LocationListener? = null

    fun puesta(ctx: Context) = ctx.ajustes().contains("casa")
    fun preciso(ctx: Context) = ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
    fun siempre(ctx: Context) = ctx.checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION) == PackageManager.PERMISSION_GRANTED
    fun prendida(ctx: Context) = ctx.getSystemService(LocationManager::class.java).isLocationEnabled
    private fun servicio(ctx: Context): String {
        val m = ctx.getSystemService(LocationManager::class.java)
        val hay = m.allProviders
        return (if (Build.VERSION.SDK_INT >= 31 && LocationManager.FUSED_PROVIDER in hay) LocationManager.FUSED_PROVIDER else if (LocationManager.NETWORK_PROVIDER in hay) LocationManager.NETWORK_PROVIDER else LocationManager.GPS_PROVIDER)
    }

    /** Lo que se le manda a la PC; null si este teléfono no participa. */
    fun dice(ctx: Context): String? = if (!puesta(ctx)) null else when (if (preciso(ctx) && SystemClock.elapsedRealtime() - hora < VALE) cerca else null) { true -> "si"; false -> "no"; null -> "no se" }

    fun olvidar(ctx: Context) { ctx.ajustes().edit().remove("casa").apply(); parar(ctx); cerca = null }

    fun parar(ctx: Context) { oyente?.let { ctx.getSystemService(LocationManager::class.java).removeUpdates(it) }; oyente = null }

    /** Se llama al empezar y cada 10 minutos. cambio: cuando llegó o se fue. */
    fun mirar(ctx: Context, cambio: () -> Unit) {
        if (!puesta(ctx) || !preciso(ctx)) return parar(ctx)
        try {
            val m = ctx.getSystemService(LocationManager::class.java)
            if (oyente == null) {
                val o = object : LocationListener {
                    override fun onLocationChanged(l: Location) { if (llego(ctx, l)) cambio() }
                    override fun onProviderDisabled(p: String) {}
                    override fun onProviderEnabled(p: String) {}
                    @Deprecated("Android 10 todavía lo llama") override fun onStatusChanged(p: String?, s: Int, e: Bundle?) {}
                }
                m.requestLocationUpdates(servicio(ctx), 3 * 60_000L, 0f, o, Looper.getMainLooper())
                oyente = o
            }
            if (Build.VERSION.SDK_INT >= 30) m.getCurrentLocation(servicio(ctx), null, ctx.mainExecutor) { l -> if (l != null && llego(ctx, l)) cambio() }
        } catch (_: Exception) {}   // sacaron el permiso o no hay ese servicio: queda en «no se»
    }

    /** Dónde está ahora, para recordar la casa. */
    fun ahora(ctx: Context, listo: (Location?) -> Unit) {
        try {
            val m = ctx.getSystemService(LocationManager::class.java)
            if (Build.VERSION.SDK_INT >= 30) m.getCurrentLocation(servicio(ctx), null, ctx.mainExecutor) { listo(it) }
            else @Suppress("DEPRECATION") m.requestSingleUpdate(servicio(ctx), object : LocationListener {
                override fun onLocationChanged(l: Location) = listo(l)
                override fun onProviderDisabled(p: String) = listo(null)
                override fun onProviderEnabled(p: String) {}
                @Deprecated("Android 10 todavía lo llama") override fun onStatusChanged(p: String?, s: Int, e: Bundle?) {}
            }, Looper.getMainLooper())
        } catch (_: Exception) { listo(null) }
    }

    fun recordar(ctx: Context, l: Location) {
        ctx.ajustes().edit().putString("casa", "${l.latitude},${l.longitude}").commit()
        cerca = null; hora = 0; llego(ctx, l)
    }

    private fun llego(ctx: Context, l: Location): Boolean {
        val casa = ctx.ajustes().getString("casa", null)?.split(",") ?: return false
        if (SystemClock.elapsedRealtimeNanos() - l.elapsedRealtimeNanos > VALE * 1_000_000 || l.accuracy > 500) return false
        val r = FloatArray(1)
        Location.distanceBetween(casa[0].toDouble(), casa[1].toDouble(), l.latitude, l.longitude, r)
        val antes = cerca
        hora = SystemClock.elapsedRealtime()
        if (r[0] - minOf(l.accuracy, 100f) <= CERCA) { afuera = 0; cerca = true }
        else if (r[0] - l.accuracy > LEJOS) { if (++afuera >= 2) cerca = false }
        else afuera = 0
        return antes != cerca
    }
}

/** Las copias de la configuración de las cámaras que guarda este teléfono, sin claves ni imágenes. */
object Copias {
    private const val CUANTAS = 10
    private fun carpeta(ctx: Context) = File(ctx.filesDir, "copias").apply { mkdirs() }
    fun todas(ctx: Context): List<File> = carpeta(ctx).listFiles { f -> f.name.endsWith(".json") }.orEmpty().sortedByDescending { it.name }

    /** huella: la que dice la PC; si ya está guardada no se baja. */
    @Synchronized fun guardar(ctx: Context, huella: String) {
        if (!Regex("[0-9a-f]{16}").matches(huella) || todas(ctx).firstOrNull()?.name?.endsWith("-$huella.json") == true) return
        val c = abrir("/avisos/perfil/copia")
        try {
            if (c.responseCode != 200) return
            val t = c.inputStream.bufferedReader().use { it.readText() }
            JSONObject(t)   // entera, o no se guarda
            val listo = File(carpeta(ctx), "${System.currentTimeMillis()}-$huella.json")
            val medio = File(carpeta(ctx), "medio")
            medio.writeText(t); medio.renameTo(listo)
            todas(ctx).drop(CUANTAS).forEach { it.delete() }
        } finally { c.disconnect() }
    }

    fun restaurar(f: File): String {
        val c = abrir("/avisos/perfil")
        try {
            c.requestMethod = "POST"; c.doOutput = true
            c.setRequestProperty("Content-Type", "application/json")
            c.outputStream.use { it.write(f.readBytes()) }
            return when (c.responseCode) {
                200 -> "Listo: se restauró la copia."
                400 -> JSONObject(c.errorStream.bufferedReader().use { it.readText() }).getString("error")
                401 -> "Se cerró tu sesión. Ingresá de nuevo en la aplicación."
                403 -> "Tu usuario puede mirar, pero no cambiar la configuración."
                else -> "La PC de las cámaras contestó con un error. No se sabe si se restauró: revisá Ajustes."
            }
        } catch (_: Exception) {
            return "No contestó la PC de las cámaras. No se sabe si se restauró: revisá Ajustes."
        } finally { c.disconnect() }
    }
}

/** Una pantalla simple: textos y botones, uno abajo del otro. */
abstract class Pantalla : ComponentActivity() {
    protected fun texto(t: String, tam: Float = 18f) = TextView(this).apply { text = t; textSize = tam; setTextColor(getColor(R.color.texto)); setPadding(0, 0, 0, 32) }
    protected fun titulo(t: String, tam: Float = 22f) = texto(t, tam).apply { isAccessibilityHeading = true; setPadding(0, if (tam > 22f) 0 else 48, 0, 16) }
    protected fun tocar(t: String, que: () -> Unit) = Button(this).apply { text = t; isAllCaps = false; textSize = 18f; setOnClickListener { que() } }
    protected fun vivo() = texto("").apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
    protected fun poner(v: TextView, t: String) { if (v.text.toString() != t) v.text = t }   // si es el mismo no se toca: así el lector no repite
    protected fun armar(vararg v: View) = setContentView(ScrollView(this).apply {
        fitsSystemWindows = true
        setBackgroundColor(getColor(R.color.fondo))
        addView(LinearLayout(context).apply { orientation = LinearLayout.VERTICAL; setPadding(48, 48, 48, 48); v.forEach { addView(it) } })
    })
}

class CasaActivity : Pantalla() {
    private lateinit var estado: TextView
    private lateinit var falta: TextView
    private lateinit var arreglar: Button
    private lateinit var recordar: Button
    private lateinit var olvidar: Button
    private var buscando = false
    private var dicho = ""   // el resultado del último toque
    private val reloj = Handler(Looper.getMainLooper())
    private val mirar = object : Runnable { override fun run() { mostrar(); reloj.postDelayed(this, 1000) } }
    private val permiso = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        if (Casa.preciso(this)) mostrar() else if (!shouldShowRequestPermissionRationale(Manifest.permission.ACCESS_FINE_LOCATION)) ajustesApp()
    }
    private val siempre = registerForActivityResult(ActivityResultContracts.RequestPermission()) { si -> if (si) AvisosService.retomar(this) else if (!shouldShowRequestPermissionRationale(Manifest.permission.ACCESS_BACKGROUND_LOCATION)) ajustesApp() }

    private fun ajustesApp() = startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))

    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        title = "Modo casa automático"
        estado = vivo()
        falta = texto("")
        arreglar = tocar("") {}
        recordar = tocar("Estoy en casa ahora: recordar este lugar") {
            buscando = true; dicho = ""; mostrar()
            Casa.ahora(this) { l ->
                buscando = false
                if (l == null || l.accuracy > 200) dicho = "No se pudo saber bien dónde estás. Probá cerca de una ventana o afuera."
                else { Casa.recordar(this, l); dicho = ""; AvisosService.actualizar(this) }
                mostrar()
            }
        }
        olvidar = tocar("Dejar de participar y olvidar el lugar") { Casa.olvidar(this); dicho = ""; AvisosService.actualizar(this); mostrar() }
        armar(titulo("Modo casa automático", 26f), estado, falta, arreglar, recordar, olvidar,
            titulo("Cómo funciona"),
            texto("Las cámaras pasan solas a «Estoy en casa» cuando se cumplen dos cosas: este teléfono está cerca, y una cámara te reconoce la cara. Cuando se van todos, cambia de nuevo."),
            texto("El lugar de tu casa queda guardado solo en este teléfono. A la PC de las cámaras le llega nada más si estás cerca o lejos. Quienes tienen permiso para todo ven ese dato y desde cuándo."),
            texto("Además, alguien con permiso para todo tiene que prenderlo y elegir cuál es tu cara, en Ajustes, Modo casa automático."),
            texto("Usa un poco más de batería."))
    }

    override fun onResume() { super.onResume(); AvisosService.retomar(this); mirar.run() }
    override fun onPause() { super.onPause(); reloj.removeCallbacks(mirar) }

    private fun mostrar() {
        val dice = Casa.dice(this)
        poner(estado, when {
            buscando -> "Buscando dónde estás."
            dicho != "" -> dicho
            dice == null -> "Este teléfono no participa."
            dice == "si" -> "Participa. Ahora está cerca de la casa."
            dice == "no" -> "Participa. Ahora está lejos de la casa."
            else -> "Participa, pero todavía no sabe si está cerca."
        })
        val (que, boton, hacer) = when {
            !Casa.preciso(this) -> Triple("Falta el permiso de ubicación. Elegí la precisa.", "Dar permiso de ubicación") { permiso.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)) }
            !Casa.siempre(this) -> Triple("Falta que funcione con la aplicación cerrada. En la pantalla que se abre, elegí «Permitir todo el tiempo» y volvé.", "Permitir todo el tiempo") { siempre.launch(Manifest.permission.ACCESS_BACKGROUND_LOCATION) }
            !Casa.prendida(this) -> Triple("La ubicación del teléfono está apagada.", "Prender la ubicación") { startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS)) }
            !AvisosService.prendidos(this) -> Triple("Necesita los avisos prendidos en este teléfono.", "Ir a los avisos") { startActivity(Intent(this, AvisosActivity::class.java)) }
            else -> Triple("", "") {}
        }
        falta.visibility = if (que == "") View.GONE else View.VISIBLE
        arreglar.visibility = falta.visibility
        poner(falta, que); poner(arreglar, boton)
        arreglar.setOnClickListener { hacer() }
        recordar.isEnabled = Casa.preciso(this) && !buscando
        poner(recordar, if (dice == null) "Estoy en casa ahora: recordar este lugar" else "Cambiar el lugar por donde estoy ahora")
        olvidar.visibility = if (dice == null) View.GONE else View.VISIBLE
    }
}

class CopiasActivity : Pantalla() {
    private lateinit var estado: TextView
    private lateinit var lista: LinearLayout
    private var ocupado = false

    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        title = "Copias de la configuración"
        estado = vivo()
        lista = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        armar(titulo("Copias de la configuración", 26f), estado,
            texto("Con los avisos prendidos, este teléfono guarda una copia cada vez que cambia la configuración, y conserva las últimas 10. Tu usuario tiene que tener permiso para todo."),
            tocar("Guardar una copia ahora") { hacer("Guardando.") {
                val c = abrir("/avisos/nuevos")
                try {
                    val h = if (c.responseCode == 200) JSONObject(c.inputStream.bufferedReader().use { it.readText() }).optString("perfil") else ""
                    if (h == "") "No se pudo. Fijate que hayas ingresado y que tu usuario tenga permiso para todo."
                    else { Copias.guardar(this, h); if (Copias.todas(this).firstOrNull()?.name?.endsWith("-$h.json") == true) "Guardada: la copia más nueva está al día." else "No se pudo guardar." }
                } catch (_: Exception) { "No contestó la PC de las cámaras." } finally { c.disconnect() }
            } },
            titulo("Copias en este teléfono"), lista,
            titulo("Qué guarda"),
            texto("Los avisos y horarios, los días de grabación, los lugares pintados, lo que se busca, adónde apuntan las cámaras y la lista de cámaras. No guarda videos, fotos, caras ni claves."))
        listar()
    }

    private fun hacer(mientras: String, que: () -> String) {
        if (ocupado) return
        ocupado = true
        estado.text = mientras
        thread {
            val r = que()
            runOnUiThread { ocupado = false; if (!isDestroyed) { estado.text = r; listar() } }
        }
    }

    private fun listar() {
        lista.removeAllViews()
        val hay = Copias.todas(this)
        if (hay.isEmpty()) lista.addView(texto("Todavía no hay ninguna."))
        val f = SimpleDateFormat("EEEE d 'de' MMMM 'a las' HH:mm", Locale("es", "AR"))
        hay.forEachIndexed { k, copia ->
            val cuando = f.format(Date(copia.name.substringBefore('-').toLong())) + if (k == 0) ", la más nueva" else ""
            lista.addView(tocar("Restaurar la del $cuando") {
                AlertDialog.Builder(this).setTitle("¿Restaurar esta copia?")
                    .setMessage("La configuración de las cámaras vuelve a como estaba el ${cuando.substringBefore(",")}, para todos. Si entonces se guardaban menos días de video, se borra el video que sobra.")
                    .setPositiveButton("Restaurar") { _, _ -> hacer("Restaurando.") { Copias.restaurar(copia) } }.setNegativeButton("Cancelar", null).show()
            })
        }
    }
}

package com.matias.aicam

import android.Manifest
import android.annotation.SuppressLint
import android.app.AlertDialog
import android.app.DownloadManager
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.os.Environment
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.webkit.CookieManager
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import org.json.JSONObject

private const val SERVIDOR = BuildConfig.SERVIDOR

/**
 * Las páginas de las cámaras, con todo lo fijo (estilos, letra, dibujos y programas) adentro de la aplicación.
 * Del servidor baja solo lo que cambia. Si allá hay una versión más nueva de algo, su dirección es otra: se baja
 * esa vez y queda guardada, hasta que la aplicación se actualice.
 */
class MainActivity : ComponentActivity() {

    private lateinit var web: WebView
    private lateinit var error: LinearLayout

    /** Dirección con versión → archivo de assets/interfaz. Lo arma scripts/interfaz.sh. */
    private val adentro by lazy {
        val j = JSONObject(assets.open("interfaz/indice.json").bufferedReader().use { it.readText() })
        j.keys().asSequence().associateWith { j.getString(it) }
    }

    private var pedido: ValueCallback<Array<Uri>>? = null
    private val elegir = registerForActivityResult(ActivityResultContracts.GetMultipleContents()) { uris ->
        pedido?.onReceiveValue(uris.toTypedArray()); pedido = null
    }

    private var microfono: PermissionRequest? = null
    private val permisoMicrofono = registerForActivityResult(ActivityResultContracts.RequestPermission()) { si ->
        microfono?.run { if (si) grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) else deny() }; microfono = null
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this).apply {
            setBackgroundColor(getColor(R.color.fondo))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.userAgentString += " AIcamApp/" + BuildConfig.VERSION_CODE
            webViewClient = Cliente()
            webChromeClient = Pagina()
            setDownloadListener { url, _, _, _, _ -> if (url.startsWith(SERVIDOR)) bajar(Uri.parse(url)) }   // los enlaces marcados como descarga
        }
        error = armarError()
        setContentView(FrameLayout(this).apply {
            fitsSystemWindows = true
            addView(web); addView(error)
        })
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (error.visibility != View.VISIBLE && web.canGoBack()) web.goBack() else finish()
            }
        })
        if (savedInstanceState == null || web.restoreState(savedInstanceState) == null) web.loadUrl(adonde(intent))
        pedirPermisoActualizar()
    }

    /** La página que pide la notificación que se tocó. Siempre de nuestro servidor: solo se elige qué página. */
    private fun adonde(i: Intent) = i.data?.takeIf { it.scheme == "aicam" }?.encodedSchemeSpecificPart?.takeIf { it.startsWith("/") }?.let { SERVIDOR.trimEnd('/') + it } ?: SERVIDOR

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.data != null) { mostrarError(false); web.loadUrl(adonde(intent)) }
    }

    private var ofreciendo = false
    private fun ofrecerAvisos() {
        val prefs = getSharedPreferences("ajustes", MODE_PRIVATE)
        if (ofreciendo || isFinishing || prefs.getBoolean("avisosOfrecidos", false) || AvisosService.prendidos(this)) return
        ofreciendo = true
        val listo = { prefs.edit().putBoolean("avisosOfrecidos", true).apply() }
        AlertDialog.Builder(this)
            .setTitle("Avisos en este teléfono")
            .setMessage("AIcam puede avisarte directo, sin otra aplicación. Android te va a pedir dos permisos: mostrar notificaciones, y seguir conectada aunque ahorre batería. Se cambia en Ajustes, Avisos en este aparato.")
            .setPositiveButton("Prender los avisos") { _, _ -> listo(); startActivity(Intent(this, AvisosActivity::class.java).putExtra("prender", true)) }
            .setNegativeButton("Ahora no") { _, _ -> listo() }
            .show()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        web.saveState(outState)
    }

    override fun onResume() {
        super.onResume()
        web.onResume()
        CamaraService.retomar(this)
        AvisosService.retomar(this)
        if (!CamaraService.activo) Thread {   // actualizarse la cerraría, y desde atrás Android no deja prender la cámara
            val v = Updater.revisionRapida(this) ?: return@Thread
            if (!Updater.puedeInstalar(this) || CamaraService.activo) return@Thread
            avisar("Hay una versión nueva de la aplicación. Se instala sola: cuando se cierre, volvé a abrirla.")
            try { Updater.instalar(this, v) } catch (e: Exception) { avisar("No pude bajar la versión nueva. Pruebo más tarde.") }
        }.start()
    }

    override fun onPause() {
        super.onPause()
        web.onPause()   // sin mirar no se gastan datos en video
        CookieManager.getInstance().flush()   // que no vuelva a pedir la clave
    }

    override fun onDestroy() {
        web.destroy()
        super.onDestroy()
    }

    /** El lector de pantalla lee solo estos carteles. */
    private fun avisar(t: String) = runOnUiThread { if (!isDestroyed) Toast.makeText(this, t, Toast.LENGTH_LONG).show() }

    private fun pedirPermisoActualizar() {
        val prefs = getSharedPreferences("ajustes", MODE_PRIVATE)
        if (Updater.puedeInstalar(this) || prefs.getBoolean("permisoPedido", false)) return
        prefs.edit().putBoolean("permisoPedido", true).apply()
        AlertDialog.Builder(this)
            .setTitle("Actualizaciones automáticas")
            .setMessage("Para que la aplicación se actualice sola, Android pide un permiso. Tocá Dar permiso y activá la opción que aparece.")
            .setPositiveButton("Dar permiso") { _, _ ->
                startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
            }
            .setNegativeButton("Ahora no", null)
            .show()
    }

    private fun armarError() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER
        setBackgroundColor(getColor(R.color.fondo))
        setPadding(48, 48, 48, 48)
        visibility = View.GONE
        isClickable = true
        addView(TextView(context).apply {
            text = "No pude conectarme con las cámaras. Fijate que el teléfono tenga internet. Si tiene, puede ser que la PC de las cámaras esté apagada o sin internet."
            textSize = 18f
            setTextColor(getColor(R.color.texto))
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        })
        addView(Button(context).apply {
            text = "Reintentar"
            setOnClickListener { mostrarError(false); if (web.url.isNullOrEmpty()) web.loadUrl(SERVIDOR) else web.reload() }
        })
    }

    private fun mostrarError(si: Boolean) {
        error.visibility = if (si) View.VISIBLE else View.GONE
        web.visibility = if (si) View.GONE else View.VISIBLE   // que el lector no recorra la página rota de atrás
    }

    /** Los videos y los casos van a Descargas, con la notificación de Android. */
    private fun bajar(u: Uri) {
        val caso = u.path == "/casos/bajar"
        val nombre = if (caso) "AIcam-caso-${u.getQueryParameter("id")}.zip" else "AIcam-${u.getQueryParameter("camara")}-${u.getQueryParameter("desde")?.substringBefore('.')}.mp4"
        try {
            getSystemService(DownloadManager::class.java).enqueue(DownloadManager.Request(u)
                .addRequestHeader("Cookie", CookieManager.getInstance().getCookie(SERVIDOR).orEmpty())
                .setTitle(nombre)
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                .setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, nombre.replace(Regex("[^\\w.-]"), "_")))
            avisar("Se está descargando. Queda en la carpeta Descargas.")
        } catch (e: Exception) {
            avisar("No pude empezar la descarga.")
        }
    }

    private inner class Cliente : WebViewClient() {
        override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest): Boolean {
            val u = r.url
            if (!u.toString().startsWith(SERVIDOR)) return true   // nada de afuera se abre acá adentro
            if (u.path == "/telefono") { startActivity(Intent(this@MainActivity, CamaraActivity::class.java)); return true }
            if (u.path == "/avisos/navegador") { startActivity(Intent(this@MainActivity, AvisosActivity::class.java)); return true }
            if (u.path == "/avisos/presencia/telefono") { startActivity(Intent(this@MainActivity, CasaActivity::class.java)); return true }
            if (u.path == "/avisos/perfil") { startActivity(Intent(this@MainActivity, CopiasActivity::class.java)); return true }
            if (u.path == "/casos/bajar" || u.path == "/clip" && u.getQueryParameter("bajar") != null) { bajar(u); return true }
            return false
        }

        override fun shouldInterceptRequest(v: WebView, r: WebResourceRequest): WebResourceResponse? {
            if (r.method != "GET" || !r.url.toString().startsWith(SERVIDOR)) return null
            val archivo = adentro["${r.url.path}?${r.url.query}"] ?: return null
            val tipo = when (archivo.substringAfterLast('.')) {
                "js" -> "text/javascript"; "css" -> "text/css"; "svg" -> "image/svg+xml"; else -> "font/woff2"
            }
            return WebResourceResponse(tipo, if (tipo.startsWith("font")) null else "utf-8", 200, "OK",
                mapOf("Cache-Control" to "no-store", "Access-Control-Allow-Origin" to SERVIDOR.trimEnd('/')), assets.open("interfaz/$archivo"))
        }

        override fun onReceivedError(v: WebView, r: WebResourceRequest, e: WebResourceError) {
            if (r.isForMainFrame) mostrarError(true)
        }

        override fun onPageFinished(v: WebView, url: String) {
            if (Uri.parse(url).path == "/login") v.clearCache(true)   // se cerró la sesión: que no queden fotos guardadas
            else if (error.visibility != View.VISIBLE && url.startsWith(SERVIDOR)) {
                if (AvisosService.sinSesion) AvisosService.retomar(this@MainActivity)   // recién ingresó
                ofrecerAvisos()
            }
        }
    }

    private inner class Pagina : WebChromeClient() {
        override fun onShowFileChooser(v: WebView, cb: ValueCallback<Array<Uri>>, p: FileChooserParams): Boolean {
            pedido?.onReceiveValue(null)
            pedido = cb
            elegir.launch("image/*")   // lo único que se carga son fotos de caras
            return true
        }

        override fun onPermissionRequest(r: PermissionRequest) {
            if (!SERVIDOR.startsWith(r.origin.toString().trimEnd('/')) || r.resources.toList() != listOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) return r.deny()
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) return r.grant(r.resources)
            microfono?.deny()
            microfono = r
            permisoMicrofono.launch(Manifest.permission.RECORD_AUDIO)
        }
    }
}

package com.matias.aicam

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts

/** La pantalla «Usar este teléfono como cámara». */
class CamaraActivity : ComponentActivity() {
    private lateinit var boton: Button
    private lateinit var estado: TextView
    private lateinit var cual: RadioGroup
    private val reloj = Handler(Looper.getMainLooper())
    private val prefs by lazy { getSharedPreferences("ajustes", MODE_PRIVATE) }

    private val permisos = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { dados ->
        if (dados[Manifest.permission.CAMERA] == true || checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) CamaraService.prender(this)
        else {
            poner(estado, "Sin el permiso de la cámara no se puede. En la pantalla que se abre, entrá a Permisos, Cámara, y elegí Permitir.")
            reloj.removeCallbacks(mirar)
            if (!shouldShowRequestPermissionRationale(Manifest.permission.CAMERA)) startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
        }
    }

    private val mirar = object : Runnable {
        override fun run() { mostrar(); reloj.postDelayed(this, 1000) }
    }

    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        title = "Usar este teléfono como cámara"
        fun texto(t: String, tamano: Float = 18f) = TextView(this).apply { text = t; textSize = tamano; setTextColor(getColor(R.color.texto)); setPadding(0, 0, 0, 32) }
        estado = texto("").apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        boton = Button(this).apply {
            isAllCaps = false; textSize = 18f
            setOnClickListener {
                if (CamaraService.activo) startService(Intent(this@CamaraActivity, CamaraService::class.java).setAction(CamaraService.PARAR))
                else permisos.launch(listOfNotNull(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO, if (Build.VERSION.SDK_INT >= 33) Manifest.permission.POST_NOTIFICATIONS else null).toTypedArray())
            }
        }
        cual = RadioGroup(this).apply {
            fun opcion(n: Int, t: String) = addView(RadioButton(context).apply { id = n; text = t; textSize = 18f; minHeight = (48 * resources.displayMetrics.density).toInt() })
            opcion(1, "Cámara de atrás"); opcion(2, "Cámara de adelante")
            check(if (prefs.getBoolean("adelante", false)) 2 else 1)
            setOnCheckedChangeListener { _, n -> prefs.edit().putBoolean("adelante", n == 2).apply() }
            setPadding(0, 0, 0, 32)
        }
        setContentView(ScrollView(this).apply {
            fitsSystemWindows = true
            addView(LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(48, 48, 48, 48)
                addView(texto("Usar este teléfono como cámara", 26f).apply { isAccessibilityHeading = true })
                addView(estado); addView(cual); addView(boton)
                addView(texto("Antes de empezar", 22f).apply { isAccessibilityHeading = true; setPadding(0, 48, 0, 16) })
                addView(texto("Dejalo enchufado, porque gasta mucha batería, y conectado a wifi: usa alrededor de 0,7 GB por hora."))
                addView(texto("Ponelo fijo y acostado, así abarca más a los costados. La imagen se endereza sola."))
                addView(texto("Podés apagar la pantalla. Queda una notificación mientras transmite, y ahí también se apaga."))
                addView(texto("Mientras es una cámara, la aplicación no se actualiza. Si el teléfono se reinicia, abrí la aplicación para que siga."))
            })
        })
    }

    override fun onResume() { super.onResume(); mirar.run() }
    override fun onPause() { super.onPause(); reloj.removeCallbacks(mirar) }

    /** Cambia el texto solo si es otro: así el lector de pantalla no repite. */
    private fun poner(v: TextView, t: String) { if (v.text.toString() != t) v.text = t }

    private fun mostrar() {
        val activo = CamaraService.activo
        poner(estado, CamaraService.estado + if (activo && !CamaraService.acostado) " El teléfono está parado: si lo acostás, abarca más." else "")
        poner(boton, if (activo) "Dejar de transmitir" else "Empezar a transmitir")
        for (i in 0 until cual.childCount) cual.getChildAt(i).isEnabled = !activo
    }
}

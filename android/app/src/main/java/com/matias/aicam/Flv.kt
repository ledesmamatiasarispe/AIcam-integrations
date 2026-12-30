package com.matias.aicam

import java.io.ByteArrayOutputStream

/** Arma FLV, el formato más simple que entiende la PC de las cámaras: una cabecera y después pedazos de video H264 y sonido AAC. */
object Flv {
    fun cabecera(conSonido: Boolean) = byteArrayOf('F'.code.toByte(), 'L'.code.toByte(), 'V'.code.toByte(), 1, if (conSonido) 5 else 1, 0, 0, 0, 9, 0, 0, 0, 0)

    private fun pedazo(tipo: Int, ms: Int, vararg partes: ByteArray): ByteArray {
        val largo = partes.sumOf { it.size }
        return ByteArrayOutputStream(largo + 15).apply {
            write(tipo); tres(largo); tres(ms); write(ms ushr 24); tres(0)
            partes.forEach { write(it) }
            cuatro(largo + 11)
        }.toByteArray()
    }

    private fun ByteArrayOutputStream.tres(n: Int) { write(n ushr 16); write(n ushr 8); write(n) }
    private fun ByteArrayOutputStream.cuatro(n: Int) { write(n ushr 24); tres(n) }

    /** Los datos con que arranca el decodificador: van antes del primer cuadro. */
    fun inicioVideo(sps: ByteArray, pps: ByteArray) = pedazo(9, 0, byteArrayOf(0x17, 0, 0, 0, 0), ByteArrayOutputStream().apply {
        write(1); write(sps, 1, 3); write(0xFF); write(0xE1)
        write(sps.size ushr 8); write(sps.size); write(sps)
        write(1); write(pps.size ushr 8); write(pps.size); write(pps)
    }.toByteArray())

    fun inicioSonido(asc: ByteArray) = pedazo(8, 0, byteArrayOf(0xAF.toByte(), 0), asc)

    fun video(cuadro: ByteArray, clave: Boolean, ms: Int) = pedazo(9, ms, byteArrayOf(if (clave) 0x17 else 0x27, 1, 0, 0, 0), ByteArrayOutputStream(cuadro.size + 16).apply {
        partes(cuadro).forEach { cuatro(it.size); write(it) }
    }.toByteArray())

    fun sonido(datos: ByteArray, ms: Int) = pedazo(8, ms, byteArrayOf(0xAF.toByte(), 1), datos)

    /** Android separa las partes de un cuadro con 0 0 1 (o 0 0 0 1). FLV las quiere con su largo adelante. */
    fun partes(b: ByteArray): List<ByteArray> {
        val r = ArrayList<ByteArray>()
        var desde = -1
        var i = 0
        while (i + 2 < b.size) {
            if (b[i].toInt() == 0 && b[i + 1].toInt() == 0 && b[i + 2].toInt() == 1) {
                if (desde >= 0) r.add(b.copyOfRange(desde, if (i > desde && b[i - 1].toInt() == 0) i - 1 else i))
                desde = i + 3
                i += 3
            } else i++
        }
        if (desde in 0 until b.size) r.add(b.copyOfRange(desde, b.size))
        return r
    }
}

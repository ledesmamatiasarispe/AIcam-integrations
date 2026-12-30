import java.util.Properties

plugins {
    id("com.android.application")
}

// Clave permanente de firma: vive FUERA del repositorio (~/.android-keys). Tiene que ser siempre
// la misma para que el teléfono acepte las actualizaciones.
val firma = Properties().apply {
    val f = file(System.getProperty("user.home") + "/.android-keys/aicam.properties")
    if (f.exists()) f.inputStream().use { load(it) }
}

android {
    namespace = "com.matias.aicam"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.matias.aicam"
        minSdk = 29
        targetSdk = 36
        versionCode = 5
        versionName = "1.1"
        // La dirección de las cámaras no va al repositorio, que es público: vive al lado de la clave de firma
        buildConfigField("String", "SERVIDOR", "\"${firma.getProperty("direccion") ?: "https://camaras.invalid"}/\"")
    }
    buildFeatures { buildConfig = true }
    signingConfigs {
        create("permanente") {
            if (firma.isNotEmpty()) {
                storeFile = file(firma.getProperty("storeFile"))
                storePassword = firma.getProperty("storePassword")
                keyAlias = firma.getProperty("keyAlias")
                keyPassword = firma.getProperty("keyPassword")
            }
        }
    }
    buildTypes {
        debug {
            // Copia de prueba: se instala al lado de la de verdad
            applicationIdSuffix = ".prueba"
        }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"))
            signingConfig = signingConfigs.getByName(if (firma.isNotEmpty()) "permanente" else "debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.activity:activity-ktx:1.11.0")
}

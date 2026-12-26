import org.gradle.api.tasks.Sync

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

// The engine is the same Python package the desktop app uses, minus its Qt interface.
val engineDir = rootProject.file("../docknife")
val engineCopy = layout.buildDirectory.dir("engine")
val copyEngine by tasks.registering(Sync::class) {
    from(engineDir) {
        exclude("ui/**", "__main__.py", "**/__pycache__/**")
    }
    into(engineCopy.map { it.dir("docknife") })
}

// Wheels built by .github/workflows/android-wheels.yml (PyMuPDF, pikepdf, Pillow): no Android
// builds of them exist on PyPI. Pass -PdkWheels=<folder>, or put them in android/build/wheels.
val wheels = (findProperty("dkWheels") as String?) ?: rootProject.file("build/wheels").path

// One version for both apps: taken from the engine, so a release tag, the desktop app and the APK agree.
val appVersion = Regex("__version__ = \"([0-9]+)\\.([0-9]+)\\.([0-9]+)\"")
    .find(engineDir.resolve("__init__.py").readText())
    ?: error("No __version__ = \"x.y.z\" in docknife/__init__.py")
val (major, minor, patch) = appVersion.destructured

// Release signing comes from the environment (CI secrets), never from a file in the repo.
val releaseKeystore: String? = System.getenv("BK_KEYSTORE")

android {
    namespace = "app.breadknife"
    compileSdk = 36

    defaultConfig {
        applicationId = "app.breadknife"
        minSdk = 24
        targetSdk = 36
        versionCode = major.toInt() * 10000 + minor.toInt() * 100 + patch.toInt()
        versionName = "$major.$minor.$patch"
        ndk {
            // Phones; -PdkAbi=x86_64 builds for an emulator on a PC (CI's smoke test).
            abiFilters += listOf((findProperty("dkAbi") as String?) ?: "arm64-v8a")
        }
    }

    signingConfigs {
        if (releaseKeystore != null) {
            create("release") {
                storeFile = file(releaseKeystore)
                storeType = "pkcs12"
                storePassword = System.getenv("BK_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("BK_KEY_ALIAS") ?: "breadknife"
                keyPassword = System.getenv("BK_KEYSTORE_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true
        }
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
        pip {
            options("--find-links", wheels)
            install("pymupdf==1.28.2")
            install("pikepdf==10.18.5")
            install("pillow==13.0.0")
            install("pypdfium2==5.15.2")
            install("platformdirs>=4")
        }
        // Tesseract needs its language files as real files.
        extractPackages("docknife")
    }
    sourceSets {
        getByName("main") {
            srcDir(engineCopy)
        }
    }
}

tasks.named("preBuild") {
    dependsOn(copyEngine)
}
tasks.matching { it.name.endsWith("PythonSources") }.configureEach {
    dependsOn(copyEngine)
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2025.12.00")
    implementation(composeBom)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    debugImplementation("androidx.compose.ui:ui-tooling")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.9.0")
    implementation("androidx.core:core-ktx:1.16.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.11.0")
}

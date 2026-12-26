plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "net.puck.watch"
    compileSdk = 35

    defaultConfig {
        applicationId = "net.puck.watch"
        minSdk = 30          // Wear OS 3: Galaxy Watch 4 and later, every Pixel Watch
        targetSdk = 34
        versionCode = 38
        versionName = "1.11.0"
        buildConfigField("String", "PUCK_SERVER", "\"${project.property("puckServer")}\"")
        buildConfigField("String", "PUCK_AWAY", "\"${project.property("puckAway")}\"")
    }
    buildTypes {
        // What goes on the watch: compiled ahead of time and not debuggable (a debuggable app runs
        // the Opus encoder far slower). Signed with the debug key, so it installs over the debug build.
        getByName("release") {
            // R8: only the classes and resources the app really uses (Guava, Compose and the rest
            // come in whole otherwise).
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.getByName("debug")
        }
    }
    // src/test/java/android: the few Android classes that PuckClient and Timers touch, standing in on this machine.
    // Four test classes at a time: one after another they took six and a half minutes (./gradlew -PtestForks=1: as before).
    testOptions {
        unitTests.isReturnDefaultValues = true
        unitTests.all { it.maxHeapSize = "768m"; it.maxParallelForks = (findProperty("testForks") as String?)?.toInt() ?: 4 }
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.wear.compose:compose-material:1.4.0")
    implementation("androidx.wear.compose:compose-foundation:1.4.0")
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    // The watch face's complication (next timer, live) and the tile (talk, timers, the wrist).
    implementation("androidx.wear.watchface:watchface-complications-data-source-ktx:1.2.1")
    implementation("androidx.wear.tiles:tiles:1.4.1")
    implementation("androidx.wear.protolayout:protolayout:1.2.1")
    implementation("androidx.wear.protolayout:protolayout-expression:1.2.1")   // the tile's countdown, run by the watch
    // Staying on the watch: dim (ambient) when the wrist drops, an icon on the watch face.
    implementation("androidx.wear:wear:1.3.0") {
        exclude(group = "androidx.fragment")   // old Fragments, used only by the ambient API we don't use
    }
    implementation("androidx.wear:wear-ongoing:1.0.0")
    // The watch's own health service (heart rate, daily steps, activity, in the background too):
    // a thin client for a service the watch already runs.
    implementation("androidx.health:health-services-client:1.1.0-beta01")
    // Its API returns Guava's ListenableFuture; Guava is already in the app at runtime through the
    // health client itself. compileOnly, same version: the compiler sees it, the app gains nothing.
    compileOnly("com.google.guava:guava:32.0.1-android")
    // Way.kt against a stand-in server with real TLS, on this machine: ./gradlew testDebugUnitTest
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation("com.squareup.okhttp3:okhttp-tls:4.12.0")
    testImplementation("org.json:json:20240303")
}

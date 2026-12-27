import java.util.zip.ZipFile

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "net.puck.watch"
    compileSdk { version = release(37) { minorApiLevel = 2 } }

    defaultConfig {
        applicationId = "net.puck.watch"
        minSdk = 30          // Wear OS 3: Galaxy Watch 4 and later, every Pixel Watch
        targetSdk = 37
        versionCode = 40
        versionName = "1.12.1"
        // A newer one of the same code, to try the app's own update with, on an emulator (README.md): -PtrialCode=40
        (findProperty("trialCode") as String?)?.let { versionCode = it.toInt(); versionName = "$versionName.$it" }
        buildConfigField("String", "PUCK_SERVER", "\"${project.property("puckServer")}\"")
        buildConfigField("String", "PUCK_AWAY", "\"${project.property("puckAway")}\"")
        // (in the manifest too: there the app that it is to take the place of can read them, OnWatch.wrong)
        listOf("puckServer", "puckAway").forEach { manifestPlaceholders[it] = project.property(it) as String }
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
    // (for such a trial: what that emulator trusts, in place of what a watch does)
    (findProperty("trialRes") as String?)?.let { dir -> listOf("debug", "release").forEach { sourceSets.getByName(it).res.srcDir(dir) } }
    // src/test/java/android: the few Android classes that PuckClient and Timers touch, standing in on this machine.
    // Four test classes at a time: one after another they took six and a half minutes (./gradlew -PtestForks=1: as before).
    testOptions {
        unitTests.isReturnDefaultValues = true
        unitTests.all {
            it.maxHeapSize = "768m"; it.maxParallelForks = (findProperty("testForks") as String?)?.toInt() ?: 4
            // What they write goes into the build's own folder, afresh each time. (/tmp is memory on many computers.)
            val written = layout.buildDirectory.dir("test-files/${it.name}").get().asFile
            it.doFirst { written.deleteRecursively(); written.mkdirs() }
            it.systemProperty("java.io.tmpdir", written.path)
        }
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin { compilerOptions { jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17 } }

// Compiled as soon as it is in. After adb has put the app in, tools/watch-install has the watch compile it; an update that comes
// over the air has nobody to do that, and would run slower until some night on the charger. But Android 15 and later compile what a
// profile names while they put an app in, if it is at this place in the APK (artd.cc, ExtractEmbeddedProfileToFd) and in the form that
// Android itself writes. The build makes one like that anyway, for app stores: out of src/main/baseline-prof.txt and the libraries' own.
abstract class ProfileForTheInstall : DefaultTask() {
    @get:InputFile abstract val made: RegularFileProperty
    @get:OutputDirectory abstract val assets: DirectoryProperty
    @TaskAction fun put() = ZipFile(made.get().asFile).use { z ->
        val to = assets.file("art-profile/baseline.prof").get().asFile
        to.parentFile.mkdirs()
        to.writeBytes(z.getInputStream(z.getEntry("primary.prof")).readBytes())
    }
}
androidComponents.onVariants(androidComponents.selector().withBuildType("release")) { app ->
    val profile = tasks.register<ProfileForTheInstall>("profileForTheInstall") {
        dependsOn("compileReleaseArtProfile")
        made = layout.buildDirectory.file("intermediates/dex_metadata_directory/release/compileReleaseArtProfile/0/.dm")   // (0: Android 12 on)
    }
    app.sources.assets!!.addGeneratedSourceDirectory(profile, ProfileForTheInstall::assets)
}

dependencies {
    implementation("androidx.activity:activity-compose:1.13.1")
    implementation("androidx.wear.compose:compose-material:1.7.2")
    implementation("androidx.wear.compose:compose-foundation:1.7.2")
    implementation("androidx.core:core-ktx:1.20.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.11.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    // The watch face's complication (next timer, live) and the tile (talk, timers, the wrist).
    implementation("androidx.wear.watchface:watchface-complications-data-source-ktx:1.3.0")
    implementation("androidx.wear.tiles:tiles:1.6.2")
    implementation("androidx.wear.protolayout:protolayout:1.4.2")
    implementation("androidx.wear.protolayout:protolayout-expression:1.4.2")   // the tile's countdown, run by the watch
    // Staying on the watch: dim (ambient) when the wrist drops, an icon on the watch face.
    implementation("androidx.wear:wear:1.4.0") {
        exclude(group = "androidx.fragment")   // old Fragments, used only by the ambient API we don't use
    }
    implementation("androidx.wear:wear-ongoing:1.1.1")
    // The watch's own health service (heart rate, daily steps, activity, in the background too):
    // a thin client for a service the watch already runs.
    implementation("androidx.health:health-services-client:1.1.0")
    // Its API returns Guava's ListenableFuture; Guava is already in the app at runtime through the
    // health client itself. compileOnly, same version: the compiler sees it, the app gains nothing.
    compileOnly("com.google.guava:guava:32.0.1-android")
    // Way.kt against a stand-in server with real TLS, on this machine: ./gradlew testDebugUnitTest
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation("com.squareup.okhttp3:okhttp-tls:4.12.0")
    testImplementation("org.json:json:20240303")
}

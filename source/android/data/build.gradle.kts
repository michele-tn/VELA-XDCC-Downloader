plugins {
    alias(libs.plugins.android.library)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.ksp)
}

android {
    namespace = "it.vela.xdcc.data"
    compileSdk = 37
    // Compose 1.13.x requires API 37.1 at compile time (AAR metadata check); targetSdk stays 37.
    compileSdkMinor = 1
    defaultConfig {
        minSdk = 29
        consumerProguardFiles("consumer-rules.pro")
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    testOptions {
        unitTests.isIncludeAndroidResources = true
        unitTests.all {
            it.systemProperty("vela.fixtures", rootProject.file("../fixtures").absolutePath)
            // -PvelaBench=200000 for the full index measurement (slow under Robolectric).
            it.systemProperty("vela.bench", (project.findProperty("velaBench") ?: "20000").toString())
        }
    }
}

ksp {
    arg("room.schemaLocation", "$projectDir/schemas")
}

dependencies {
    api(project(":core-irc"))
    // api: VelaDatabase extends RoomDatabase and is exposed to the app module.
    api(libs.room.runtime)
    implementation(libs.room.ktx)
    ksp(libs.room.compiler)
    implementation(libs.datastore.preferences)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)
    testImplementation(libs.junit)
    testImplementation(libs.robolectric)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.androidx.test.ext.junit)
}

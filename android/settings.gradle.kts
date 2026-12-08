pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
        maven("https://jitpack.io") {               // NewPipeExtractor (YouTube)
            content { includeGroupByRegex("com\\.github\\..*") }
        }
    }
}
rootProject.name = "MuzakkPlayer"
include(":app")

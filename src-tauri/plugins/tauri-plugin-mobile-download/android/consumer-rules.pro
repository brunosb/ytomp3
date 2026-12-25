# Tauri reflects the plugin, command args and activity/permission callbacks.
-keep class com.bruno.ytomp3.download.MobileDownloadPlugin { *; }
-keep class com.bruno.ytomp3.download.DownloadArgs { *; }
-keepattributes RuntimeVisibleAnnotations,AnnotationDefault,Signature
# The extractor uses Jackson to deserialize its metadata classes.
-keep class com.yausername.youtubedl_android.mapper.** { *; }

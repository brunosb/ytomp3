# Tauri reflects the plugin, command args and activity/permission callbacks.
-keep class com.bruno.ytomp3.download.MobileDownloadPlugin { *; }
-keep class com.bruno.ytomp3.download.DownloadArgs { *; }
-keepattributes RuntimeVisibleAnnotations,AnnotationDefault,Signature
# The extractor uses Jackson to deserialize its metadata classes.
-keep class com.yausername.youtubedl_android.mapper.** { *; }
# Commons Compress ExtraFieldUtils registers ZIP fields with Class.newInstance().
# Keep their public no-arg constructors, but allow R8 to rename the classes.
-keep,allowobfuscation class * implements org.apache.commons.compress.archivers.zip.ZipExtraField {
    public <init>();
}

from django.contrib import admin
from .models import RecognitionSession, RecognitionImage, RecognitionObject, BinCalibration, BinCapacityReading, BinStateEvent

@admin.register(RecognitionSession)
class RecognitionSessionAdmin(admin.ModelAdmin):
    list_display = ['id', 'final_class', 'final_confidence', 'status', 'completed_at']
    list_filter = ['status', 'final_class', 'created_at']
    search_fields = ['id', 'folder_name', 'final_class']
    readonly_fields = ['id', 'created_at', 'updated_at']
    ordering = ['-started_at']

@admin.register(RecognitionImage)
class RecognitionImageAdmin(admin.ModelAdmin):
    list_display = ['session_id', 'camera_index', 'attempt_no', 'image_kind', 'object_count', 'recognized']
    list_filter = ['image_kind', 'recognized', 'created_at']
    search_fields = ['session_id']
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['-created_at']

@admin.register(RecognitionObject)
class RecognitionObjectAdmin(admin.ModelAdmin):
    list_display = ['image_id', 'class_name', 'confidence']
    list_filter = ['class_name', 'confidence']
    search_fields = ['class_name']
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['-created_at']

@admin.register(BinCalibration)
class BinCalibrationAdmin(admin.ModelAdmin):
    list_display = ['machine_id', 'class_name', 'empty_distance_cm', 'full_distance_cm']
    list_filter = ['machine_id', 'class_name']
    search_fields = ['class_name']
    readonly_fields = ['updated_at']

@admin.register(BinCapacityReading)
class BinCapacityReadingAdmin(admin.ModelAdmin):
    list_display = ['machine_id', 'class_name', 'distance_cm', 'fill_percent', 'status', 'recorded_at']
    list_filter = ['machine_id', 'class_name', 'status', 'recorded_at']
    search_fields = ['class_name']
    readonly_fields = ['recorded_at']
    ordering = ['-recorded_at']

@admin.register(BinStateEvent)
class BinStateEventAdmin(admin.ModelAdmin):
    list_display = ['machine_id', 'class_name', 'state', 'started_at', 'ended_at']
    list_filter = ['machine_id', 'class_name', 'state', 'started_at']
    search_fields = ['class_name']
    readonly_fields = ['started_at', 'ended_at']
    ordering = ['-started_at']

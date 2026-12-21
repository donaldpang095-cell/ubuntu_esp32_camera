from django.db import models


class RecognitionSession(models.Model):
    id = models.CharField(max_length=96, primary_key=True)
    machine_id = models.IntegerField()
    folder_name = models.CharField(max_length=160, unique=True)
    final_class = models.CharField(max_length=128, null=True, blank=True)
    final_class_id = models.IntegerField(null=True, blank=True)
    final_confidence = models.FloatField(null=True, blank=True)
    image_count = models.IntegerField(default=0)
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    processing_ms = models.FloatField(null=True, blank=True)
    vote_result_json = models.JSONField(null=True, blank=True)
    status = models.CharField(max_length=32, default='running')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'recognition_session'
        managed = False
        verbose_name = '识别会话'
        verbose_name_plural = '识别会话'

    def __str__(self):
        return f"{self.id} - {self.final_class}"


class RecognitionImage(models.Model):
    session_id = models.CharField(max_length=96)
    camera_index = models.IntegerField()
    position = models.CharField(max_length=64)
    attempt_no = models.IntegerField()
    image_kind = models.CharField(max_length=32)
    image_path = models.TextField(null=True, blank=True)
    object_count = models.IntegerField(default=0)
    recognized = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'recognition_image'
        managed = False
        verbose_name = '识别图像'
        verbose_name_plural = '识别图像'

    def __str__(self):
        return f"{self.session_id} - {self.position}"


class RecognitionObject(models.Model):
    image_id = models.BigIntegerField()
    class_id = models.IntegerField()
    class_name = models.CharField(max_length=128)
    confidence = models.FloatField()
    bbox_x1 = models.FloatField()
    bbox_y1 = models.FloatField()
    bbox_x2 = models.FloatField()
    bbox_y2 = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'recognition_object'
        managed = False
        verbose_name = '识别对象'
        verbose_name_plural = '识别对象'

    def __str__(self):
        return f"{self.class_name} ({self.confidence:.2f})"


class BinCalibration(models.Model):
    machine_id = models.IntegerField(primary_key=True)
    class_id = models.IntegerField()
    class_name = models.CharField(max_length=64)
    empty_distance_cm = models.FloatField()
    full_distance_cm = models.FloatField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'bin_calibration'
        managed = False
        unique_together = [['machine_id', 'class_id']]
        verbose_name = '垃圾桶标定'
        verbose_name_plural = '垃圾桶标定'

    def __str__(self):
        return f"{self.class_name} (empty={self.empty_distance_cm}, full={self.full_distance_cm})"


class BinCapacityReading(models.Model):
    machine_id = models.IntegerField()
    class_id = models.IntegerField()
    class_name = models.CharField(max_length=64)
    distance_cm = models.FloatField(null=True, blank=True)
    fill_percent = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=32, default='timeout')
    recorded_at = models.DateTimeField()

    class Meta:
        db_table = 'bin_capacity_reading'
        managed = False
        verbose_name = '容量读数'
        verbose_name_plural = '容量读数'

    def __str__(self):
        fill = f"{self.fill_percent:.1f}%" if self.fill_percent is not None else "未知"
        return f"{self.class_name}: {fill} ({self.status})"


class BinStateEvent(models.Model):
    STATE_CHOICES = [
        ('normal', '正常'),
        ('empty', '空'),
        ('full', '满'),
        ('error', '故障'),
    ]

    machine_id = models.IntegerField()
    class_id = models.IntegerField()
    class_name = models.CharField(max_length=64)
    state = models.CharField(max_length=16, choices=STATE_CHOICES)
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    start_distance_cm = models.FloatField(null=True, blank=True)
    start_fill_percent = models.FloatField(null=True, blank=True)

    class Meta:
        db_table = 'bin_state_event'
        managed = False
        verbose_name = '容量状态事件'
        verbose_name_plural = '容量状态事件'

    def __str__(self):
        state_label = dict(self.STATE_CHOICES).get(self.state, self.state)
        return f"{self.class_name}: {state_label} ({self.started_at})"

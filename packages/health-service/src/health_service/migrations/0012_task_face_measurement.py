"""仅放宽面部采集成组约束，保留历史记录、草稿与文件投影关系。"""

from typing import ClassVar

from django.db import migrations, models


class Migration(migrations.Migration):
    """允许面部主动或无扰来源及零实际时长，不回填数据。"""

    dependencies: ClassVar[list] = [("health_service", "0011_task_measurement")]

    operations: ClassVar[list] = [
        migrations.RemoveConstraint(
            model_name="task",
            name="health_task_measurement_valid",
        ),
        migrations.AlterField(
            model_name="task",
            name="capture_mode",
            field=models.CharField(
                max_length=16,
                null=True,
                blank=True,
                db_comment="提交时冻结的采集来源；接触式 active，面部 active/passive",
            ),
        ),
        migrations.AddConstraint(
            model_name="task",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(
                        capture_method__isnull=True,
                        capture_mode__isnull=True,
                        duration_ms__isnull=True,
                    )
                    | models.Q(
                        capture_method__isnull=False,
                        capture_mode__isnull=False,
                        duration_ms__isnull=False,
                        capture_method__in=["fingertip", "fingertip_chest"],
                        capture_mode="active",
                        duration_ms__gt=0,
                    )
                    | models.Q(
                        capture_method__isnull=False,
                        capture_mode__isnull=False,
                        duration_ms__isnull=False,
                        capture_method="face",
                        capture_mode__in=["active", "passive"],
                        duration_ms__gte=0,
                    )
                ),
                name="health_task_measurement_valid",
            ),
        ),
    ]

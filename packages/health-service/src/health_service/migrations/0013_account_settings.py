"""为全局账号增加认证版本和可空私有头像引用。"""

from django.db import migrations, models


class Migration(migrations.Migration):
    """保留历史账号身份、凭据、来源和所有业务外键。"""

    dependencies = [("health_service", "0012_task_face_measurement")]

    operations = [
        migrations.AddField(
            model_name="user",
            name="auth_version",
            field=models.PositiveBigIntegerField(
                default=0,
                db_comment="认证版本；实际修改凭据时递增，使此前所有渠道令牌失效",
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="avatar_storage_key",
            field=models.CharField(
                max_length=255,
                null=True,
                blank=True,
                db_comment="私有头像相对存储键；为空表示未设置头像，不属于健康资料",
            ),
        ),
    ]

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("commands", "0002_command_log_silent"),
    ]

    operations = [
        migrations.RenameField(model_name="commandlog", old_name="reply_token", new_name="token"),
        migrations.RemoveField(model_name="commandlog", name="late_replied_at"),
        migrations.AddField(
            model_name="commandlog",
            name="last_activity_at",
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.CreateModel(
            name="BotMessage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("telegram_message_id", models.BigIntegerField(blank=True, null=True)),
                ("text", models.TextField(blank=True)),
                ("buttons", models.JSONField(blank=True, default=list)),
                ("callback_url", models.TextField(blank=True)),
                ("context", models.JSONField(blank=True, null=True)),
                ("keep_buttons", models.BooleanField(default=False)),
                ("pressed_at", models.DateTimeField(blank=True, null=True)),
                ("log", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="bot_messages",
                                          to="commands.commandlog")),
            ],
            options={"ordering": ["created_at"]},
        ),
    ]

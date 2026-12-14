"""The built-in "Plain message" campaign template for installs set up before it existed (content.services:
ensure_plain_template does the same at first-run setup)."""
import secrets

from django.db import migrations
from django.utils import translation
from django.utils.translation import gettext as _

KEY = "campaign.plain"


def add(apps, schema_editor):
    Language = apps.get_model("core", "Language")
    Template = apps.get_model("content", "Template")
    Content = apps.get_model("content", "Content")
    languages = list(Language.objects.all())
    if not languages or Template.objects.filter(key=KEY).exists():
        return
    template = Template.objects.create(key=KEY, kind="campaign", message_type="newsletter", name="Plain message")
    for language in languages:
        with translation.override(language.code):
            texts = [_("Hi {first_name},"), _("Write your message here.")]
        blocks = [{"id": "b" + secrets.token_hex(4), "type": "text", "text": str(t)} for t in texts]
        Content.objects.create(template=template, language=language.code, form="email", mode="visual", blocks=blocks)


class Migration(migrations.Migration):
    dependencies = [("content", "0002_template_essential"), ("core", "0001_initial")]
    operations = [migrations.RunPython(add, migrations.RunPython.noop)]

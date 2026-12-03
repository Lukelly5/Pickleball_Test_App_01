from django.db import migrations, models

import accounts.models


def fill_join_codes(apps, schema_editor):
    Organization = apps.get_model("accounts", "Organization")
    for org in Organization.objects.filter(join_code__isnull=True):
        org.join_code = accounts.models.new_join_code()
        org.save(update_fields=["join_code"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="organization",
            name="join_code",
            field=models.CharField(max_length=32, null=True, editable=False),
        ),
        migrations.RunPython(fill_join_codes, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="organization",
            name="join_code",
            field=models.CharField(
                max_length=32, unique=True, default=accounts.models.new_join_code, editable=False
            ),
        ),
    ]

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_firmware', '0007_alter_bios_manufacturer'),
    ]

    operations = [
        migrations.RenameField(
            model_name='biosassignment',
            old_name='comment',
            new_name='comments',
        ),
        migrations.RenameField(
            model_name='firmwareassignment',
            old_name='comment',
            new_name='comments',
        ),
    ]

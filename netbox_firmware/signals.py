import logging
import os
from django.db.models.signals import post_save, post_delete, pre_delete, pre_save
from django.dispatch import receiver

from netbox_firmware.models import *

### This is needed to delete the file from the storage when the Firmware or BIOS object is deleted or the file is changed. ###
@receiver(pre_save, sender=Bios)
@receiver(pre_save, sender=Firmware)
def delete_old_file_on_change(sender, instance, **kwargs):
    if not instance.pk:
        return

    try:
        old_instance = sender.objects.get(pk=instance.pk)
    except sender.DoesNotExist:
        return
    old_file = old_instance.file
    new_file = instance.file

    if not old_file:
        return

    if old_file and old_file != new_file:
        if os.path.isfile(old_file.path):
            os.remove(old_file.path)

### ------------------------------------------------------- ###
### Keep the global search index up to date
### ------------------------------------------------------- ###
### The search index of an assignment contains values of related objects (firmware/bios name,
### device/module name, serial and type). NetBox only re-indexes the object that is saved itself,
### so re-index the assignments when one of those related objects changes.

from django.db import transaction
from django.db.models.signals import m2m_changed

from dcim.models import Device, Module
from netbox.search.backends import search_backend


def _reindex(queryset):
    instances = list(queryset)
    if instances:
        transaction.on_commit(lambda: search_backend.cache(instances))


@receiver(post_save, sender=Firmware)
def reindex_firmware_assignments(sender, instance, created, **kwargs):
    if not created:
        _reindex(FirmwareAssignment.objects.filter(firmware=instance))


@receiver(post_save, sender=Bios)
def reindex_bios_assignments(sender, instance, created, **kwargs):
    if not created:
        _reindex(BiosAssignment.objects.filter(bios=instance))


@receiver(post_save, sender=Device)
@receiver(post_save, sender=Module)
def reindex_hardware_assignments(sender, instance, created, **kwargs):
    if created:
        return
    field = 'device' if sender is Device else 'module'
    _reindex(FirmwareAssignment.objects.filter(**{field: instance}))
    _reindex(BiosAssignment.objects.filter(**{field: instance}))


### Supported device/module types are many-to-many and are saved after the object itself
@receiver(m2m_changed, sender=Firmware.device_type.through)
@receiver(m2m_changed, sender=Firmware.module_type.through)
@receiver(m2m_changed, sender=Bios.device_type.through)
@receiver(m2m_changed, sender=Bios.module_type.through)
def reindex_supported_types(sender, instance, action, reverse, model, pk_set, **kwargs):
    if action not in ('post_add', 'post_remove', 'post_clear'):
        return
    if not reverse:
        _reindex([instance])
    elif pk_set:
        # Changed from the device type / module type side: re-index the affected firmware/bios
        _reindex(model.objects.filter(pk__in=pk_set))

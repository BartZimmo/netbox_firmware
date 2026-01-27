import strawberry_django

from netbox.graphql.filters import BaseModelFilter

from netbox_firmware import filtersets, models

__all__ = (
    'FirmwareFilter',
    'FirmwareAssignmentFilter',
)

@strawberry_django.filter(models.Firmware, lookups=True)
class FirmwareFilter(BaseModelFilter):
    pass

@strawberry_django.filter(models.FirmwareAssignment, lookups=True)
class FirmwareAssignmentFilter(BaseModelFilter):
    pass

@strawberry_django.filter(models.Bios, lookups=True)
class BiosFilter(BaseModelFilter):
    pass

@strawberry_django.filter(models.BiosAssignment, lookups=True)
class BiosAssignmentFilter(BaseModelFilter):
    pass

import strawberry_django

from netbox.graphql.filters import BaseModelFilter

from netbox_firmware import filtersets, models

__all__ = (
    'FirmwareFilter',
    'FirmwareAssignmentFilter',
)

@strawberry_django.filter_type(models.Firmware, lookups=True)
class FirmwareFilter(BaseModelFilter):
    pass

@strawberry_django.filter_type(models.FirmwareAssignment, lookups=True)
class FirmwareAssignmentFilter(BaseModelFilter):
    pass

@strawberry_django.filter_type(models.Bios, lookups=True)
class BiosFilter(BaseModelFilter):
    pass

@strawberry_django.filter_type(models.BiosAssignment, lookups=True)
class BiosAssignmentFilter(BaseModelFilter):
    pass

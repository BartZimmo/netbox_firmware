from netbox.search import SearchIndex, register_search
from . import models

### Weights: lower = more relevant (NetBox core uses e.g. serial 60, name 100, description 500, comments 5000).
### Non-model attributes (properties) can be indexed in 'fields'; they are stored as text.
### 'display_attrs' must be real model fields: NetBox looks up their verbose_name for the result badges.


@register_search
class FirmwareIndex(SearchIndex):
    model = models.Firmware
    fields = (
        ('name', 100),
        ('file_name', 200),
        ('supported_types', 300),   # property: supported device/module type models
        ('description', 500),
        ('comments', 5000),
    )
    display_attrs = (
        'status', 'manufacturer', 'file_name', 'description',
    )


@register_search
class FirmwareAssignmentIndex(SearchIndex):
    model = models.FirmwareAssignment
    fields = (
        ('hardware_sn', 60),        # property: serial of the device/module
        ('firmware', 100),
        ('device', 100),
        ('module', 100),
        ('ticket_number', 200),
        ('hardware_type', 300),     # property: device type / module type
        ('description', 500),
        ('comments', 5000),
    )
    display_attrs = (
        'firmware', 'device', 'module', 'ticket_number', 'patch_date',
    )


@register_search
class BiosIndex(SearchIndex):
    model = models.Bios
    fields = (
        ('name', 100),
        ('file_name', 200),
        ('supported_types', 300),   # property: supported device/module type models
        ('description', 500),
        ('comments', 5000),
    )
    display_attrs = (
        'status', 'manufacturer', 'file_name', 'description',
    )


@register_search
class BiosAssignmentIndex(SearchIndex):
    model = models.BiosAssignment
    fields = (
        ('hardware_sn', 60),        # property: serial of the device/module
        ('bios', 100),
        ('device', 100),
        ('module', 100),
        ('ticket_number', 200),
        ('hardware_type', 300),     # property: device type / module type
        ('description', 500),
        ('comments', 5000),
    )
    display_attrs = (
        'bios', 'device', 'module', 'ticket_number', 'patch_date',
    )

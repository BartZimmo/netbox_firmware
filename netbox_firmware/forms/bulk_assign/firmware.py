from django.utils.translation import gettext_lazy as _

from utilities.forms.fields import DynamicModelChoiceField
from utilities.forms.rendering import FieldSet

from netbox_firmware.models import Firmware, FirmwareAssignment
from netbox_firmware.utils import ASSIGNABLE_STATUSES
from .base import BaseBulkAssignForm

__all__ = (
    'FirmwareBulkAssignForm',
)


class FirmwareBulkAssignForm(BaseBulkAssignForm):
    image_field = 'firmware'
    image_model = Firmware
    assignment_model = FirmwareAssignment

    firmware = DynamicModelChoiceField(
        queryset=Firmware.objects.all(),
        required=True,
        selector=True,
        label=_('Firmware'),
        help_text=_('Only showing Active and Staged'),
        query_params={'status__in': ASSIGNABLE_STATUSES},
    )

    # Re-rendered via HTMX when the firmware changes
    fieldsets = (
        FieldSet('firmware', name=_('Firmware')),
        FieldSet('devices', 'modules', name=_('Hardware')),
    )

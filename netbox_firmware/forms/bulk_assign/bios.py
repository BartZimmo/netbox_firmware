from django.utils.translation import gettext_lazy as _

from utilities.forms.fields import DynamicModelChoiceField
from utilities.forms.rendering import FieldSet

from netbox_firmware.models import Bios, BiosAssignment
from netbox_firmware.utils import ASSIGNABLE_STATUSES
from .base import BaseBulkAssignForm

__all__ = (
    'BiosBulkAssignForm',
)


class BiosBulkAssignForm(BaseBulkAssignForm):
    image_field = 'bios'
    image_model = Bios
    assignment_model = BiosAssignment

    bios = DynamicModelChoiceField(
        queryset=Bios.objects.all(),
        required=True,
        selector=True,
        label=_('BIOS'),
        help_text=_('Only showing Active and Staged'),
        query_params={'status__in': ASSIGNABLE_STATUSES},
    )

    # Re-rendered via HTMX when the bios changes
    fieldsets = (
        FieldSet('bios', name=_('BIOS')),
        FieldSet('devices', 'modules', name=_('Hardware')),
    )

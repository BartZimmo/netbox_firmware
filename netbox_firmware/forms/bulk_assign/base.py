from django import forms
from django.utils.translation import gettext_lazy as _

from dcim.models import Device, Module
from utilities.forms.fields import CommentField, DynamicModelMultipleChoiceField
from utilities.forms.rendering import FieldSet
from utilities.forms.widgets import DatePicker

from netbox_firmware.utils import ASSIGNABLE_STATUSES, get_images_for_hardware

__all__ = (
    'BaseBulkAssignForm',
)


class BaseBulkAssignForm(forms.Form):
    """
    Assign one firmware/bios to multiple devices and/or modules at once.
    One separate assignment is created per device/module.

    The device/module fields only offer hardware that:
      * has a device type / module type supported by the selected image
      * does not have an assignment yet
    Selecting an image re-renders the form (HTMX) so those filters are applied.

    When devices/modules are preselected (e.g. from the Device / Module list), the
    firmware/bios field only offers images compatible with all of them.
    """
    image_field = None        # 'firmware' or 'bios'
    image_model = None        # Firmware or Bios
    assignment_model = None   # FirmwareAssignment or BiosAssignment

    devices = DynamicModelMultipleChoiceField(
        queryset=Device.objects.all(),
        required=False,
        selector=True,
        label=_('Devices'),
    )
    modules = DynamicModelMultipleChoiceField(
        queryset=Module.objects.all(),
        required=False,
        selector=True,
        label=_('Modules'),
        context={'parent': 'device'},
    )
    description = forms.CharField(required=False)
    ticket_number = forms.CharField(required=False, label=_('Ticket Number'))
    patch_date = forms.DateField(required=False, label=_('Patch Date'), widget=DatePicker())
    comments = CommentField()

    # Rendered outside the HTMX-refreshed part of the page: NetBox does not re-initialise
    # the date picker (flatpickr) after an HTMX swap.
    update_fieldset = FieldSet('ticket_number', 'patch_date', 'description', 'comments', name=_('Update'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        image_field = self.fields[self.image_field]
        # Re-render the form when the firmware/bios changes, so the hardware fields get filtered (mimic HTMXSelect)
        image_field.widget.attrs.update({
            'hx-get': '.',
            'hx-include': '#form_fields',
            'hx-target': '#form_fields',
        })

        self.image = self._get_selected_image()
        self.preselected = {
            'devices': self._get_selected_ids('devices'),
            'modules': self._get_selected_ids('modules'),
        }
        self._configure_image_field()
        self._configure_hardware_field('devices', 'device', 'device_type')
        self._configure_hardware_field('modules', 'module', 'module_type')

    def _get_selected_ids(self, field_name):
        if self.is_bound:
            values = self.data.getlist(field_name) if hasattr(self.data, 'getlist') else self.data.get(field_name)
        else:
            values = self.initial.get(field_name)
        if values in (None, ''):
            return []
        if not isinstance(values, (list, tuple)):
            values = [values]
        ids = []
        for value in values:
            try:
                ids.append(int(getattr(value, 'pk', value)))
            except (TypeError, ValueError):
                continue
        return ids

    def _configure_image_field(self):
        """
        With preselected hardware, only offer images compatible with all of it.
        """
        if not (self.preselected['devices'] or self.preselected['modules']):
            return
        field = self.fields[self.image_field]
        compatible = get_images_for_hardware(
            self.image_model, self.preselected['devices'], self.preselected['modules']
        )
        field.queryset = compatible
        selectable_ids = list(compatible.filter(status__in=ASSIGNABLE_STATUSES).values_list('pk', flat=True))
        label = self.image_model._meta.verbose_name
        if selectable_ids:
            field.widget.add_query_params({'id': selectable_ids})
            field.help_text = _(
                'Only showing Active and Staged items compatible with all selected devices/modules'
            )
        else:
            field.disabled = True
            field.help_text = _(
                'No Active or Staged {label} supports all selected devices/modules '
                '(different manufacturers or types without a common {label}?)'
            ).format(label=label)

    def _get_selected_image(self):
        if self.is_bound:
            value = self.data.get(self.image_field)
        else:
            value = self.initial.get(self.image_field)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        if isinstance(value, self.image_model):
            return value
        if value in (None, ''):
            return None
        try:
            return self.image_model.objects.filter(pk=int(value)).first()
        except (TypeError, ValueError):
            return None

    def _configure_hardware_field(self, field_name, hw_field, type_field):
        """
        Limit the device/module field to hardware of a supported type that has no assignment yet.
        """
        field = self.fields[field_name]
        label = self.image_model._meta.verbose_name

        if self.image is None:
            if self.preselected[field_name]:
                # Preselected hardware: keep it selectable, only hide hardware which already has an assignment
                assigned_ids = self.assignment_model.objects.filter(
                    **{f'{hw_field}__isnull': False}
                ).values_list(f'{hw_field}_id', flat=True)
                field.queryset = field.queryset.exclude(pk__in=assigned_ids)
                field.help_text = _('Select a {label} to see all compatible {hw}s').format(label=label, hw=hw_field)
            else:
                field.disabled = True
                field.help_text = _('Select a {label} first').format(label=label)
            return

        type_ids = list(getattr(self.image, type_field).values_list('pk', flat=True))
        if not type_ids:
            field.disabled = True
            field.help_text = _('This {label} does not support any {type}').format(
                label=label, type=type_field.replace('_', ' ')
            )
            return

        # Hardware of a supported type which already has an assignment
        assigned_ids = list(
            self.assignment_model.objects.filter(**{
                f'{hw_field}__isnull': False,
                f'{hw_field}__{type_field}__in': type_ids,
            }).values_list(f'{hw_field}_id', flat=True)
        )

        field.queryset = field.queryset.filter(
            **{f'{type_field}__in': type_ids}
        ).exclude(pk__in=assigned_ids)

        query_params = {f'{type_field}_id': type_ids}
        if assigned_ids:
            query_params['id__n'] = assigned_ids
        field.widget.add_query_params(query_params)
        field.help_text = _(
            'Only showing {hw}s of a supported {type} without an existing assignment'
        ).format(hw=hw_field, type=type_field.replace('_', ' '))

    def clean(self):
        super().clean()
        if 'devices' in self.errors or 'modules' in self.errors:
            return self.cleaned_data
        if not self.cleaned_data.get('devices') and not self.cleaned_data.get('modules'):
            raise forms.ValidationError(_('Select at least one device or module.'))
        return self.cleaned_data

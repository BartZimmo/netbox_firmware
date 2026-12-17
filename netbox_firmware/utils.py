import logging

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.shortcuts import redirect, render
from django.utils.translation import gettext_lazy as _
from django.views.generic import View
from django.db.models import Q
from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.core.exceptions import ImproperlyConfigured
from django.db.models.signals import pre_save

from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django_tables2 import tables
from dcim.models import Device, Module, Rack
from netbox.object_actions import ObjectAction
from netbox.plugins import get_plugin_config
from utilities.exceptions import PermissionsViolation
from utilities.forms import restrict_form_fields
from utilities.htmx import htmx_partial
from utilities.permissions import get_permission_for_model
from utilities.querydict import normalize_querydict
from utilities.views import GetReturnURLMixin, ObjectPermissionRequiredMixin
from .choices import FirmwareStatusChoices

class FirmwareColumn(tables.Column):
    def render(self, value, record):
        # `record` is een Device instance
        assignments = record.FirmwareAssignment.all()
        if not assignments:
            return "-"
        links = [
            format_html(
                '<a href="{}">{}</a>',
                reverse('plugins:netbox_firmware:firmwareassignment', args=[a.pk]),
                a.firmware
            )
            for a in assignments
        ]
        return format_html_join(", ", "{}", ((link,) for link in links))

class BiosColumn(tables.Column):
    def render(self, value, record):
        # `record` is een Device instance
        assignments = record.BiosAssignment.all()
        if not assignments:
            return "-"
        links = [
            format_html(
                '<a href="{}">{}</a>',
                reverse('plugins:netbox_firmware:biosassignment', args=[a.pk]),
                a.bios
            )
            for a in assignments
        ]
        return format_html_join(", ", "{}", ((link,) for link in links))

def get_prechange_field(obj, field_name):
    """Get value from obj._prechange_snapshot. If field is a relation,
    return object instance.
    """
    value = getattr(obj, '_prechange_snapshot', {}).get(field_name)
    if value is None:
        return None
    field = obj._meta.get_field(field_name)
    if field.is_relation:
        rel_obj = field.related_model.objects.filter(pk=value).first()
        if rel_obj:
            return rel_obj
        else:
            return None
    return value


def get_plugin_setting(setting_name):
    return get_plugin_config('netbox_firmware', setting_name)


def get_status_for(status):
    status_name = get_plugin_setting(status + '_status_name')
    if status_name is None:
        return None
    if status_name not in dict(FirmwareStatusChoices):
        raise ImproperlyConfigured(
            f'netbox_firmware plugin configuration defines status {status_name}, but it is not defined in FIELD_CHOICES["netbox_firmware.Firmware.status"]'
        )
    return status_name


def get_all_statuses_for(status):
    status_names = get_plugin_setting(status + '_additional_status_names')
    status_names = set(status_names)
    # add primary status
    if primary_status := get_status_for(status):
        status_names.add(primary_status)
    if len(status_names) < 1:
        return None
    if extra_statuses := status_names.difference(set(dict(FirmwareStatusChoices))):
        raise ImproperlyConfigured(
            f'netbox_firmware plugin configuration defines statuses {extra_statuses}, but these are not defined in FIELD_CHOICES["netbox_firmware.Firmware.status"]'
        )
    return list(status_names)


def get_tags_that_protect_firmware_from_deletion():
    """Return a list of tags that prevent an firmware from being deleted.

    Which tags prevent deletion is defined in the plugin configuration,
    under the key ``firmware_disable_deletion_for_tags``.

    Returns:
        list: list of tag slug strings
    """
    return get_plugin_setting('firmware_disable_deletion_for_tags')


def get_tags_and_edit_protected_firmware_fields():
    """Return a dict of tags and fields that prevent editing specified fields.

    Which tags prevent editing is defined in the plugin configuration,
    under the key ``firmware_disable_editing_fields_for_tags``.

    Structure of the dict is::

        {
            'tag_slug': ['field1', 'field2'],
            'tag_slug2': ['field1', 'field4'],
        }

    Returns:
        dict: dict of tag slug strings and list of field names
    """
    return get_plugin_setting('firmware_disable_editing_fields_for_tags')


def firmware_set_new_hw(firmware, hw):
    """
    Firmware was assigned to hardware (device/module/inventory item/rack) and we want to
    sync some field values from firmware to hardware
    Validation if firmware can be assigned to hw should be done before calling this function.
    """
    # device, module... needs None for blank firmware_tag to enforce uniqness at DB level
    new_firmware_tag = firmware.firmware_tag or None
    # device, module... does not allow serial to be null
    new_serial = firmware.serial or ''
    hw_save = False
    if hw.serial != new_serial:
        hw.serial = new_serial
        hw_save = True
    if hw.firmware_tag != new_firmware_tag:
        hw.firmware_tag = new_firmware_tag
        hw_save = True
    # handle changing of model (<kind>_type)
    if firmware.kind in ['device', 'module', 'rack']:
        firmware_type = getattr(firmware, firmware.kind+'_type')
        hw_type = getattr(hw, firmware.kind+'_type')
        if firmware_type != hw_type:
            setattr(hw, firmware.kind+'_type', firmware_type)
            hw_save = True
    if hw_save:
        hw.save()


def is_equal_none(a, b):
    """ Compare a and b as string. None is considered the same as empty string. """
    if a is None or b is None:
        return a == b or a == '' or b == ''
    return a == b


def query_located(queryset, field_name, values, firmwares_shown='all'):
    """
    Filters queryset on located values. Can filter for installed
    location/site and/or stored location/site for firmwares makred as stored.
    Args:
        * queryset - queryset of Firmware model
        * field_name - 'site' or 'location' or 'rack'
        * values - list of PKs of location types to filter on
        * firmwares_shown - 'all' or 'installed' or 'stored'
    """
    if field_name == 'rack':
        q_installed = Q(**{f'rack__in':values})
    else:
        q_installed = Q(**{f'rack__{field_name}__in':values})
    q_installed = (
        q_installed|
        Q(**{f'device__{field_name}__in':values})|
        Q(**{f'module__device__{field_name}__in':values})
    )

    # Q expressions for stored
    if field_name == 'rack':
        # storage in rack is not supported
        # generate Q() that matches none
        q_stored = Q(pk__in=[])
    elif field_name == 'location':
        q_stored = (
            Q(**{f'storage_location__in':values})&
            Q(status__in=get_all_statuses_for('stored'))
        )
    elif field_name == 'site':
        q_stored = (
            Q(**{f'storage_location__site__in':values})&
            Q(status__in=get_all_statuses_for('stored'))
        )

    if firmwares_shown == 'all':
        q = q_installed | q_stored
    elif firmwares_shown == 'installed':
        q = q_installed
    elif firmwares_shown == 'stored':
        q = q_stored
    else:
        raise Exception('unsupported')
    return queryset.filter(q)


def get_firmware_custom_fields_search_filters():
    """Returns a list of custom field filter strings that can be used in Q() filter.

    Custom fields and filters are used is defined in the plugin configuration,
    under the key ``firmware_custom_fields_search_filters``.

    Returns:
        list: list of custom field filter strings
    """
    custom_fields_filters = get_plugin_setting('firmware_custom_fields_search_filters')

    fields = []
    for field_name, filters in custom_fields_filters.items():
        for filter in filters:
            fields.append(f"custom_field_data__{field_name}__{filter}")
    return fields


def get_countdevice(model,modelfield,field):
    """
    Return a Subquery suitable for annotating a child object count.
    """
    subquery = Subquery(
        model.objects.filter(
            **{modelfield: OuterRef('pk')}
        ).order_by().values(
            modelfield
        ).annotate(
            c=Count(field)
        ).values('c')
    )

    return Coalesce(subquery, 0)


### ------------------------------------------------------- ###
### Assignment compatibility helpers (Firmware / BIOS)
### ------------------------------------------------------- ###

ASSIGNABLE_STATUSES = ['active', 'staged']


def validate_assignment_compatibility(assignment, image_field):
    """
    Model-level validation for FirmwareAssignment / BiosAssignment.

    Ensures that only one of device/module is set and that the assigned image
    (firmware or bios) belongs to the same manufacturer and supports the
    device type / module type of the hardware.

    Validation of the image compatibility only runs when the image or the
    hardware changed, so existing (legacy) assignments can still be edited.
    """

    device = assignment.device
    module = assignment.module
    image = getattr(assignment, image_field)
    label = assignment._meta.get_field(image_field).verbose_name

    if device and module:
        raise ValidationError(
            f"{assignment}: you may only select one of 'Device' or 'Module', not both."
        )
    if image is None or not (device or module):
        return

    if assignment.pk:
        current = (getattr(assignment, f'{image_field}_id'), assignment.device_id, assignment.module_id)
        old = type(assignment).objects.filter(pk=assignment.pk).values_list(
            f'{image_field}_id', 'device_id', 'module_id'
        ).first()
        if old == current:
            return

    if device:
        hardware, hardware_type, supported_types = device, device.device_type, image.device_type
        type_label = 'device type'
    else:
        hardware, hardware_type, supported_types = module, module.module_type, image.module_type
        type_label = 'module type'

    if image.manufacturer_id != hardware_type.manufacturer_id:
        raise ValidationError(
            f"{label} '{image}' is from manufacturer '{image.manufacturer}', but '{hardware}' "
            f"is from manufacturer '{hardware_type.manufacturer}'."
        )
    if not supported_types.filter(pk=hardware_type.pk).exists():
        raise ValidationError(
            f"{label} '{image}' does not support {type_label} '{hardware_type}' of '{hardware}'."
        )


def _filter_compatible_images(image_model, device_type_rows, module_type_rows):
    """
    Return the image_model (Firmware / Bios) objects that support *all* given types.
    Rows are (type_id, manufacturer_id) tuples.
    """
    queryset = image_model.objects.all()
    manufacturers = set()
    for type_id, manufacturer_id in device_type_rows:
        queryset = queryset.filter(device_type=type_id)
        manufacturers.add(manufacturer_id)
    for type_id, manufacturer_id in module_type_rows:
        queryset = queryset.filter(module_type=type_id)
        manufacturers.add(manufacturer_id)

    if len(manufacturers) > 1:
        return image_model.objects.none()
    if manufacturers:
        queryset = queryset.filter(manufacturer=manufacturers.pop())
    return queryset.distinct()


def get_compatible_images(image_model, assignments):
    """
    Return a queryset of image_model (Firmware / Bios) objects that are compatible
    with *all* hardware of the given assignments queryset.
    """
    device_rows = assignments.filter(device__isnull=False).values_list(
        'device__device_type_id', 'device__device_type__manufacturer_id'
    ).distinct()
    module_rows = assignments.filter(module__isnull=False).values_list(
        'module__module_type_id', 'module__module_type__manufacturer_id'
    ).distinct()
    return _filter_compatible_images(image_model, device_rows, module_rows)


def get_images_for_hardware(image_model, device_ids=(), module_ids=()):
    """
    Return a queryset of image_model (Firmware / Bios) objects that are compatible
    with *all* given devices and modules.
    """
    device_rows = Device.objects.filter(pk__in=device_ids).values_list(
        'device_type_id', 'device_type__manufacturer_id'
    ).distinct()
    module_rows = Module.objects.filter(pk__in=module_ids).values_list(
        'module_type_id', 'module_type__manufacturer_id'
    ).distinct()
    return _filter_compatible_images(image_model, device_rows, module_rows)


def restrict_bulk_edit_image_field(form, field_name, image_model, assignment_model):
    """
    Limit the firmware/bios field of a bulk edit form to the images that are
    compatible with all selected assignments (both for the dropdown and for
    server-side validation of the form).
    """
    pk_list = form.initial.get('pk')
    if not pk_list:
        return
    field = form.fields[field_name]
    compatible = get_compatible_images(image_model, assignment_model.objects.filter(pk__in=pk_list))
    field.queryset = compatible

    selectable_ids = list(
        compatible.filter(status__in=ASSIGNABLE_STATUSES).values_list('pk', flat=True)
    )
    if selectable_ids:
        field.widget.add_query_params({'id': selectable_ids})
        field.help_text = (
            'Only showing Active and Staged items compatible with the manufacturer and '
            'device/module type of all selected assignments'
        )
    else:
        field.disabled = True
        field.help_text = (
            'No Active or Staged item is compatible with all selected assignments '
            '(different manufacturers or device/module types selected?)'
        )


def restrict_bulk_edit_type_fields(form, image_model):
    """
    Firmware / BIOS bulk edit: limit the device type / module type fields.

    * "Device/Module Type" (fixed) and "Add Device/Module Type": only types of the manufacturer
      of the selected items. Selected items of different manufacturers -> fields disabled.
    * "Remove Device/Module Type": only the types currently linked to at least one of the
      selected items (regardless of manufacturer, so wrongly linked types can be removed).
    """
    pk_list = form.initial.get('pk')
    if not pk_list:
        return
    images = image_model.objects.filter(pk__in=pk_list)
    manufacturer_ids = set(images.values_list('manufacturer_id', flat=True))
    manufacturer = None
    if len(manufacturer_ids) == 1:
        from dcim.models import Manufacturer
        manufacturer = Manufacturer.objects.filter(pk=manufacturer_ids.pop()).first()

    for type_field in ('device_type', 'module_type'):
        type_label = type_field.replace('_', ' ')

        # Fixed assignment + Add: same manufacturer only
        for field_name in (type_field, f'add_{type_field}'):
            field = form.fields[field_name]
            if manufacturer:
                field.queryset = field.queryset.filter(manufacturer=manufacturer)
                field.widget.add_query_params({'manufacturer_id': manufacturer.pk})
                field.help_text = f'Only showing {type_label}s of manufacturer {manufacturer}'
            else:
                field.disabled = True
                field.help_text = (
                    f'The selected items have different manufacturers; '
                    f'select items of one manufacturer to set or add {type_label}s'
                )

        # Remove: only currently linked types
        field = form.fields[f'remove_{type_field}']
        linked_ids = sorted(
            pk for pk in images.values_list(type_field, flat=True).distinct() if pk is not None
        )
        field.queryset = field.queryset.filter(pk__in=linked_ids)
        if linked_ids:
            field.widget.add_query_params({'id': linked_ids})
            field.help_text = 'Only showing types linked to the selected items'
        else:
            field.disabled = True
            field.help_text = f'None of the selected items has a linked {type_label}'


### ------------------------------------------------------- ###
### Bulk assign (Firmware / BIOS): list button + base view
### ------------------------------------------------------- ###

class BulkAssign(ObjectAction):
    """
    List view button: assign one firmware/bios to multiple devices/modules.
    """
    name = 'bulk_assign'
    label = _('Bulk Assign')
    permissions_required = {'add'}
    template_name = 'netbox_firmware/buttons/bulk_assign.html'


class AssignSelectedHardware(ObjectAction):
    """
    Bulk action on the core Device / Module list views: assign a firmware or BIOS
    to the selected devices/modules (opens the bulk assign form with them preselected).
    Added to DeviceListView / ModuleListView in NetboxFirmwareConfig.ready().
    """
    name = 'bulk_assign_firmware'
    label = _('Assign')
    multi = True
    permissions_required = {'view'}
    template_name = 'netbox_firmware/buttons/assign_selected.html'

    @classmethod
    def get_url(cls, obj):
        # The template builds the URLs (one per firmware / bios)
        return None

    @classmethod
    def get_context(cls, context, obj):
        return {
            'assign_to': obj._meta.model_name,  # 'device' or 'module'
        }


class BaseBulkAssignView(GetReturnURLMixin, ObjectPermissionRequiredMixin, View):
    """
    Create one assignment per selected device/module for the selected firmware/bios.
    """
    queryset = None
    form = None
    template_name = 'netbox_firmware/bulk_assign.html'

    def get_required_permission(self):
        return get_permission_for_model(self.queryset.model, 'add')

    def _render(self, request, form):
        context = {
            'model': self.queryset.model,
            'form': form,
            'return_url': self.get_return_url(request),
        }
        if htmx_partial(request):
            return render(request, 'htmx/form.html', context)
        return render(request, self.template_name, context)

    def get(self, request):
        # normalize_querydict keeps multiple values (e.g. several devices) when the form is re-rendered
        form = self.form(initial=normalize_querydict(request.GET))
        restrict_form_fields(form, request.user)
        return self._render(request, form)

    def _preselect_hardware(self, request, assign_to):
        """
        Entry point from the Device / Module list: open the form with the selected hardware.
        Hardware which already has an assignment is left out (with a warning).
        """
        from dcim.filtersets import DeviceFilterSet, ModuleFilterSet

        model = self.queryset.model
        hw_model, filterset, field_name = {
            'device': (Device, DeviceFilterSet, 'devices'),
            'module': (Module, ModuleFilterSet, 'modules'),
        }[assign_to]

        hardware = hw_model.objects.restrict(request.user, 'view')
        if request.POST.get('_all'):
            hardware = filterset(request.GET, hardware, request=request).qs
        else:
            hardware = hardware.filter(pk__in=request.POST.getlist('pk'))

        assigned = hardware.filter(pk__in=model.objects.filter(
            **{f'{assign_to}__isnull': False}
        ).values_list(f'{assign_to}_id', flat=True))
        if assigned_names := [str(hw) for hw in assigned[:10]]:
            count = assigned.count()
            more = _(' and {count} more').format(count=count - 10) if count > 10 else ''
            messages.warning(request, _('Skipped (already has a {label}): {names}{more}').format(
                label=model._meta.verbose_name, names=', '.join(assigned_names), more=more,
            ))

        pk_list = list(hardware.exclude(pk__in=assigned).values_list('pk', flat=True))
        if not pk_list:
            messages.warning(request, _('None of the selected items can be assigned.'))
            return redirect(self.get_return_url(request))

        form = self.form(initial={field_name: pk_list})
        restrict_form_fields(form, request.user)
        return self._render(request, form)

    def post(self, request):
        logger = logging.getLogger('netbox_firmware.views.BulkAssignView')

        # Coming from the Device / Module list ("Assign" button) with preselected hardware
        assign_to = request.GET.get('assign_to')
        if assign_to in ('device', 'module') and '_create' not in request.POST:
            return self._preselect_hardware(request, assign_to)

        model = self.queryset.model
        form = self.form(data=request.POST)
        restrict_form_fields(form, request.user)

        if form.is_valid():
            image = form.cleaned_data[form.image_field]
            hardware = [('device', d) for d in form.cleaned_data['devices']] + \
                       [('module', m) for m in form.cleaned_data['modules']]
            try:
                with transaction.atomic(using=router.db_for_write(model)):
                    created = []
                    for hw_field, hw in hardware:
                        obj = model(**{
                            form.image_field: image,
                            hw_field: hw,
                            'description': form.cleaned_data['description'] or None,
                            'ticket_number': form.cleaned_data['ticket_number'] or None,
                            'patch_date': form.cleaned_data['patch_date'],
                            'comments': form.cleaned_data['comments'] or None,
                        })
                        obj.full_clean()
                        obj.save()
                        created.append(obj)

                    # Enforce object-level permissions
                    if self.queryset.filter(pk__in=[o.pk for o in created]).count() != len(created):
                        raise PermissionsViolation

                msg = _('Created {count} {object_type}').format(
                    count=len(created), object_type=model._meta.verbose_name_plural
                )
                logger.info(msg)
                messages.success(request, msg)
                return redirect(self.get_return_url(request))

            except ValidationError as e:
                for message in e.messages:
                    form.add_error(None, message)
            except PermissionsViolation:
                form.add_error(None, _('Object-level permissions violation: not allowed to create these assignments.'))

        return self._render(request, form)

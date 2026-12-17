import os
from netbox.plugins import PluginConfig
from django.conf import settings
from .version import __version__

class NetboxFirmwareConfig(PluginConfig):
    name = 'netbox_firmware'
    verbose_name = 'Netbox Firmware'
    version = __version__
    description = 'Firmware management in NetBox'
    author = 'Bart Van der Biest'
    author_email = 'bart@zimmo.be'
    base_url = 'firmware'
    min_version = '4.6.0'
    default_settings = {
        'top_level_menu': True,
    }

    def ready(self):
        firmware_dir = os.path.join(settings.MEDIA_ROOT, 'firmware-files')
        if not os.path.exists(firmware_dir):
            os.makedirs(firmware_dir)
        super().ready()
        from . import signals
        self._add_assign_button_to_hardware_lists()

    @staticmethod
    def _add_assign_button_to_hardware_lists():
        """
        Add an "Assign" (Firmware / BIOS) bulk action to the core Device and Module list views.
        NetBox has no plugin API for bulk actions on core list views, so the action is appended
        to the view's `actions` tuple. If NetBox ever changes this, only the button disappears.
        """
        try:
            from dcim.views import DeviceListView, ModuleListView
            from netbox.object_actions import BulkEdit
            from .utils import AssignSelectedHardware
        except ImportError:
            return

        for view in (DeviceListView, ModuleListView):
            actions = list(getattr(view, 'actions', ()))
            if AssignSelectedHardware in actions:
                continue
            # Place it just before "Edit Selected" (i.e. next to "Add Components" on the device list)
            index = actions.index(BulkEdit) if BulkEdit in actions else len(actions)
            actions.insert(index, AssignSelectedHardware)
            view.actions = tuple(actions)

config = NetboxFirmwareConfig
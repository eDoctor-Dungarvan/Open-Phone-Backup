"""Generate the comtypes wrappers for Windows Portable Devices before PyInstaller runs.

At runtime comtypes would try to write generated code into its own folder, which fails
inside the frozen exe (plan section 6.2). PyInstaller then bundles comtypes.gen.
"""

import comtypes.client

api = comtypes.client.GetModule("portabledeviceapi.dll")
types = comtypes.client.GetModule("portabledevicetypes.dll")
print("generated:", api.__name__, types.__name__)

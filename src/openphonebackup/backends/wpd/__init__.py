"""Windows Portable Devices (WPD) COM wrapper used by the MTP and PTP backends.

Threading rule (plan 4.4): call com_init() in every thread that uses WPD and never pass
WPD COM objects between threads.
"""

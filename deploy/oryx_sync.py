"""Moved to pms/oryx/sync.py. This old name still works (scripts and older code import it): it IS that module."""
import sys
import pms.oryx.sync as _module

sys.modules[__name__] = _module

"""Wizard specs now live in the engine (services/operation_wizards.py) so the
QML app and the Excel add-in share them."""
from caatmaster.services.operation_wizards import *  # noqa: F401,F403
from caatmaster.services.operation_wizards import SPECS, apply_spec, coerce, guess_roles  # noqa: F401

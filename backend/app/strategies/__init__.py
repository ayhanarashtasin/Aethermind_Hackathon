"""Importing this package registers every strategy plug-in. Add new strategy modules to the imports below."""
from backend.app.strategies.eq_lux import plugin as _eq_lux  # noqa: F401
from backend.app.strategies.xau_im8w import strategy as _xau_im8w  # noqa: F401

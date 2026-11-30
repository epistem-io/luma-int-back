# tests/app_stubs.py
#
# Loads single backend modules for tests without booting the `application`
# package (which starts Flask, the database and Earth Engine). Modules named in
# `real` are the real files; every other application.* import is a MagicMock.

import contextlib
import importlib
import importlib.abc
import importlib.util
import os
import sys
import types
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _StubModule(types.ModuleType):
    __path__ = []

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        value = mock.MagicMock(name='{}.{}'.format(self.__name__, name))
        setattr(self, name, value)
        return value


class _Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, real, prefixes):
        self.real, self.prefixes = real, prefixes

    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] not in self.prefixes:
            return None
        if name in self.real:
            base = os.path.join(ROOT, *name.split('.'))
            if os.path.isdir(base):
                return importlib.util.spec_from_file_location(
                    name, os.path.join(base, '__init__.py'), submodule_search_locations=[base])
            return importlib.util.spec_from_file_location(name, base + '.py')
        return importlib.util.spec_from_loader(name, self, is_package=True)

    def create_module(self, spec):
        return _StubModule(spec.name)

    def exec_module(self, module):
        pass


@contextlib.contextmanager
def stubbed(real=(), prefixes=('application', 'luma_ge')):
    """Inside the block, imports of the app resolve to the real files in `real` or to stubs."""
    def ours(name):
        return name.split('.')[0] in prefixes

    saved = {n: sys.modules.pop(n) for n in list(sys.modules) if ours(n)}
    finder = _Finder(set(real), prefixes)
    sys.meta_path.insert(0, finder)
    try:
        yield importlib.import_module
    finally:
        sys.meta_path.remove(finder)
        for n in [n for n in sys.modules if ours(n)]:
            del sys.modules[n]
        sys.modules.update(saved)

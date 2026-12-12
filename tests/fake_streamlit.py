"""A deliberately STRICT stand-in for the `streamlit` module, used only to smoke-test app.py.

It implements only Streamlit functions that really exist; anything else raises AttributeError, so a
typo or a made-up function in app.py fails the test instead of passing silently. It cannot check how the
page looks. It checks that the app's own Python logic runs, end to end, through realistic clicks.
"""
import types


class Stop(Exception):
    pass


class Rerun(Exception):
    pass


class _SessionState(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k)

    def __setattr__(self, k, v):
        self[k] = v


class _Upload:
    def __init__(self, name, data):
        self.name, self._data = name, data

    def getvalue(self):
        return self._data


class _Ctx:
    """Stands for columns / tabs / expanders / containers / the sidebar. Widgets called on it go to the fake."""

    def __init__(self, fake):
        self._fake = fake

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __getattr__(self, name):
        return getattr(self._fake, name)


class FakeStreamlit(types.ModuleType):
    def __init__(self):
        super().__init__("streamlit")
        self.session_state = _SessionState()
        self.upload = None          # _Upload or None
        self.press = []             # button label fragments that return True on the next run
        self.calls = []             # (function name, label/first arg)
        self.radios = {}            # key -> options
        self.downloads = {}         # label -> data
        self.messages = []
        self.edit_hooks = {}        # data_editor key prefix -> function(table) -> edited table (simulates typing)
        self.overrides = {}         # widget label -> value returned (for widgets without a key)
        self.sidebar = _Ctx(self)
        self.column_config = types.SimpleNamespace(NumberColumn=lambda *a, **k: None)

    # ---- helpers
    def _rec(self, name, *args):
        self.calls.append((name, args[0] if args else None))

    def _say(self, kind, text):
        self.messages.append((kind, str(text)))

    # ---- control flow
    def set_page_config(self, **k): pass
    def stop(self): raise Stop()
    def rerun(self): raise Rerun()

    def cache_data(self, *a, **k):
        if a and callable(a[0]):
            return a[0]
        return lambda f: f

    # ---- layout
    def columns(self, spec):
        n = spec if isinstance(spec, int) else len(spec)
        return [_Ctx(self) for _ in range(n)]

    def tabs(self, labels): return [_Ctx(self) for _ in labels]
    def expander(self, label, **k): return _Ctx(self)
    def container(self, **k): return _Ctx(self)
    def spinner(self, text="", **k): return _Ctx(self)

    # ---- text / status
    def title(self, t, **k): self._rec("title", t)
    def caption(self, t, **k): self._rec("caption", t)
    def markdown(self, t, **k): self._rec("markdown", t)
    def write(self, *a, **k): self._rec("write", *a)
    def info(self, t, **k): self._say("info", t)
    def success(self, t, **k): self._say("success", t)
    def warning(self, t, **k): self._say("warning", t)
    def error(self, t, **k): self._say("error", t)
    def metric(self, label, value, **k): self._rec("metric", label)

    # ---- data display
    def dataframe(self, data, **k): self._rec("dataframe", data)
    def bar_chart(self, data, **k): self._rec("bar_chart", data)

    def data_editor(self, data, key=None, **k):
        self._rec("data_editor", data)
        for prefix, hook in self.edit_hooks.items():
            if key is not None and key.startswith(prefix):
                return hook(data.copy())
        return data

    # ---- inputs
    def file_uploader(self, label, **k): return self.upload

    def button(self, label, key=None, disabled=False, **k):
        self._rec("button", label)
        hit = any(p in label or (key is not None and p in key) for p in self.press) and not disabled
        return hit

    def download_button(self, label, data, **k):
        self.downloads[label] = data
        return False

    def radio(self, label, options, key=None, **k):
        options = list(options)
        if key is None and label in self.overrides:
            return self.overrides[label]
        if key is not None:
            self.radios[key] = options
            self.session_state.setdefault(key, options[0])
            return self.session_state[key]
        return options[0]

    def text_input(self, label, key=None, value="", **k):
        self._rec("text_input", label)
        if key is not None:
            self.session_state.setdefault(key, value)
            return self.session_state[key]
        return value

    def multiselect(self, label, options, default=None, key=None, **k):
        default = list(options) if default is None else list(default)
        if key is not None:
            self.session_state.setdefault(key, default)
            return self.session_state[key]
        return default

    def progress(self, value, **k):
        self._rec("progress", value)

    def selectbox(self, label, options, key=None, **k):
        return self.radio(label, options, key=key)

    def checkbox(self, label, value=False, key=None, **k):
        if key is None and label in self.overrides:
            return self.overrides[label]
        if key is not None:
            self.session_state.setdefault(key, value)
            return self.session_state[key]
        return value

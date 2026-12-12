# CaatMaster engine

The Qt-free engine behind the CaatMaster desktop app: safe data import,
transformation steps, audit tests, reports and the `.caat` project format.
It runs the same way in the app, on a server, in a container or from an
orchestrator.

```
pip install "caatmaster @ git+https://github.com/onyekaugochukwu/caatmaster_qml@<tag>#subdirectory=engine"
```

Optional extras: `ai` (AI providers), `ml` (XGBoost, LightGBM), `xbrl`
(XBRL import), `all`.

Per-user files (settings, models, local database) live in `~/.caatmaster`,
or in the folder named by the `CAATMASTER_HOME` environment variable.

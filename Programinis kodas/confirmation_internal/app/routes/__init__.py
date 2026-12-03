import importlib
from pathlib import Path

ROUTES_DIR = Path(__file__).resolve().parent


def register_routes(app):
    for folder in sorted(p for p in ROUTES_DIR.iterdir() if p.is_dir() and not p.name.startswith("_")):
        if not (folder / f"{folder.name}.py").is_file():
            continue
        module = importlib.import_module(f"{__name__}.{folder.name}.{folder.name}")
        blueprint = getattr(module, "bp", None)
        if blueprint is None:
            raise RuntimeError(f"app/routes/{folder.name}/{folder.name}.py must define `bp`")
        app.register_blueprint(blueprint)

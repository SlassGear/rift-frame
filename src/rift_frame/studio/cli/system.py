"""library, setup, engine, native, matting, kakunouko, status and update commands."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

from libkakunouko import KitError

from ... import setup
from .. import components, h3_api, install, resources, status
from ..client import report
from ..messages import Notice
from .base import command, group, listed, path, switch
from .projects import brief

KEY_VARIABLE = "RIFT_FRAME_API_KEY"


# ---------------------------------------------------------------- library

OTHER = "other"  # the shelf of entries the site has not placed, as in the app


def matches(row, text):
    text = text.casefold()
    return any(text in (value or "").casefold() for field in ("name", "summary") for value in (row.get(field) or {}).values())


def checked(session):
    """The app checks the online list when it starts; a home that never did gets its first check here."""
    if session.state["library"]["status"] == "idle":
        session.call("library.refresh")
    return session.state["library"]


def list_library(args, session):
    library = checked(session)
    facets = library.get("facets") or {}
    placement = facets.get("placement", {})
    projects = library["items"]
    theme, motion, search = getattr(args, "theme", None), getattr(args, "motion", None), getattr(args, "search", None)
    if theme or motion:
        if not facets:
            raise Notice("library.noFilters", "The online list has no filters yet; run `library refresh` when online")
        known = {"theme": [row["id"] for row in facets["theme"]] + [OTHER], "motion": [row["id"] for row in facets["motion"]]}
        for kind, value in (("theme", theme), ("motion", motion)):
            if value and value not in known[kind]:
                raise Notice("cli.notFound", f"No {kind} {value}", {"wanted": value, "choices": known[kind]})
    if theme:
        projects = [row for row in projects if (placement.get(row["id"], {}).get("theme") or OTHER) == theme]
    if motion:
        projects = [row for row in projects if motion in placement.get(row["id"], {}).get("motion", [])]
    mine = library.get("mine", [])
    if search:
        projects = [row for row in projects if any(matches(version, search) for version in row["versions"])]
        mine = [row for row in mine if matches(row, search)]
    return {"projects": projects, "status": library["status"], "filters": {kind: facets.get(kind, []) for kind in ("theme", "motion")},
            "placement": placement, "mine": mine}


def refresh_library(args, session):
    session.call("library.refresh", force=True)
    return list_library(args, session)


def mine(session, text):
    rows = [{**row, "title": row["name"]["en"], "title_zh": row["name"]["zh-CN"]} for row in session.state["library"].get("mine", [])]
    return session.find(rows, text, "saved case", names=("title", "title_zh"))


def open_library(args, session):
    mode = "example" if args.example else "template"
    if (mode == "template") != bool(args.folder):
        raise ValueError("Give an empty folder for the new project, or --example to open the finished example")
    if args.mine:
        row = mine(session, args.id)
        if args.folder:
            Path(args.folder).mkdir(parents=True, exist_ok=True)
        session.library("library.open", id=row["id"], mine=True, mode=mode, path=args.folder, basic=args.motions == "basic")
        return brief(session)
    entry = session.find(checked(session)["items"], args.id, "library project", names=())
    versions = entry["versions"]
    row = versions[0] if args.revision is None else next((v for v in versions if v["revision"] == args.revision), None)
    if not row:
        raise Notice("library.unavailable", f"{args.id} has no revision {args.revision}",
                     {"choices": [v["revision"] for v in versions]})
    if args.folder:
        Path(args.folder).mkdir(parents=True, exist_ok=True)
    session.library("library.open", id=row["id"], revision=row["revision"], mode=mode, path=args.folder,
                    basic=args.motions == "basic")
    return brief(session)


def share(args, session):
    from .. import workspace_ops as ops
    p = session.project
    origin = p["library_origin"] or {}
    entry = {"id": args.id or origin.get("id") or "project-" + p["id"][2:14],
             "revision": args.revision or origin.get("revision", 0) + 1, "name": args.name or p["name"], "summary": args.summary,
             "author": args.author, "license": args.license, "include_video": args.include_video,
             "example": bool(p["renders"]) if args.example is None else args.example,
             "export_options": p["canvas_draft"].get("export_options") or ops.EXPORT_OPTIONS}
    Path(args.folder).mkdir(parents=True, exist_ok=True)
    return {"file": session.library("library.export", folder=args.folder, entry=entry)}


def save_case(args, session):
    from .. import workspace_ops as ops
    p = session.project
    case = {"name": args.name or p["name"], "summary": args.summary or "", "example": args.with_results is True,
            "export_options": p["canvas_draft"].get("export_options") or ops.EXPORT_OPTIONS, "locale": session.locale}
    if args.replace:
        row = mine(session, args.replace)
        if row.get("project") != p["id"]:
            raise Notice("library.unavailable", "Only a case saved from this project can be replaced")
        # What is not given stays as the case had it, in both languages.
        case["replace"] = row["id"]
        for field in ("name", "summary"):
            if getattr(args, field) is None:
                del case[field]
    ident = session.library("library.save", project=p["id"], case=case)
    return {"case": next(row for row in session.state["library"]["mine"] if row["id"] == ident)}


def import_case(args, session):
    ident = session.library("library.import", path=str(args.file))
    return {"case": next(row for row in session.state["library"]["mine"] if row["id"] == ident)}


def rename_case(args, session):
    row = mine(session, args.case)
    given = {field: getattr(args, field) for field in ("name", "summary") if getattr(args, field) is not None}
    session.call("library.update", id=row["id"], **given)
    return {"case": next(item for item in session.state["library"]["mine"] if item["id"] == row["id"])}


def remove_case(args, session):
    row = mine(session, args.case)
    session.call("library.remove", id=row["id"])
    return {"removed": True, "id": row["id"]}


# ---------------------------------------------------------------- setup

FEATURES = tuple(row["id"] for row in setup.components()["features"])


def show_sources(session):
    mirrors = session.kit("mirrors.get")
    return {"models": mirrors.get("models") or None, "runtime": mirrors.get("packs") or None}


def setup_state(session):
    components = {feature: session.kit("status", feature=feature) for feature in FEATURES}
    state = session.state
    return {"ready": (state["h3"] or {}).get("phase") == "ready" if state["h3"] else None, "h3": state["h3"],
            "engine": state["engine"]["engine"], "runtime": state["pack"], "models": state["models"],
            "optional_models": state["model_groups"], "components": components, "folders": session.kit("locations.get"),
            "sources": show_sources(session), "matting": state["matting"]}


def show_setup(args, session):
    return setup_state(session)


def check_setup(args, session):
    session.call("h3.check")
    try:
        session.wait_h3()
    except Notice as error:
        return {"status": "failed", "error": str(error), "key": error.key, "values": error.values, **setup_state(session)}
    return {"status": "done", **setup_state(session)}


def online(args, session):
    engine = session.state["engine"]
    features = ["runtime", "h3"] + ([engine["tela"]["feature"]] if engine["engine"] == "tela" and not engine["tela"]["issue"] else [])
    for feature in features:
        session.kit("install", feature=feature)
    return {"installed": features}


def sources(args, session):
    if args.default:
        session.kit("mirrors.set", models="", packs="")
    elif args.models or args.runtime:
        current = show_sources(session)
        session.kit("mirrors.set", models=args.models or current["models"] or "", packs=args.runtime or current["runtime"] or "")
    return show_sources(session)


def models(args, session):
    if bool(args.folder) == args.download:
        raise ValueError("Give --folder DIR with existing weights, or --download")
    if args.folder:
        session.kit("locations.set", kind="models", path=args.folder, keep=True)
    else:
        need_yes(args, "This downloads about 50 GB of model weights")
        session.kit("install", feature="h3")
    return dict(session.state["models"], folders=[row["path"] for row in session.kit("locations.get")["models"]])


def need_yes(args, what):
    if not args.yes:
        raise Notice("cli.confirm", f"{what}. Add --yes to go ahead", {"confirm": what})


def optional_models(args, session):
    if bool(args.download) == bool(args.model):
        raise ValueError("Give --download GROUP, or --model ID with --file or --default-folder")
    if args.download:
        if args.download not in setup.REFERENCE_GROUPS:
            raise Notice("cli.notFound", f"No optional model group is called {args.download}", {"choices": sorted(setup.REFERENCE_GROUPS)})
        need_yes(args, f"This downloads the {args.download} models")
        session.kit("install", feature=args.download)
    elif bool(args.file) == args.default_folder:
        raise ValueError("Give either --file or --default-folder")
    else:
        session.kit("model.choose", component=args.model, path=args.file or "")
    return session.state["model_groups"]


def runtime(args, session):
    if bool(args.path) == args.auto:
        raise ValueError("Give --path, or --auto to look for the runtime again")
    if args.auto:
        session.call("runtime.auto")
    else:
        session.call("runtime.select", path=args.path)
    return session.state["pack"]


def pack(args, session):
    session.kit("install", feature="runtime")
    return session.state["pack"]


def bundle(args, session):
    if args.create:
        return session.kit("bundle.create", folder=args.file, features=args.features or [])
    found = session.kit("bundle.inspect", path=args.file)
    if not args.install:
        return found
    result = session.kit("bundle.import", path=args.file, reference=args.in_place, model_folder=found["model_folder"])
    return {"installed": True, **result}


def chosen_folders(words, reference):
    """What may be the folder for files that must stay. Options may stand anywhere and have values of their own, so these are
    all words that are an absolute path or are there; only when none is, a folder still to be made can be any of them."""
    given = []
    for at, pair in enumerate(zip(words, words[1:])):
        if pair in (("locations", "set"), ("locations", "move")):
            given = words[at + 2:]
            if kind := next((word for word in given if word in ("models", "components", "updates")), None):
                given.remove(kind)
        elif pair[0] in ("use", "adopt"):
            given = words[at + 2:]
        elif reference and pair == ("bundle", "import"):
            given = words[at + 2:]
        if given:
            break
    return [word for word in given if Path(word).is_absolute() or Path(word).exists()] or given


def kakunouko(args):
    """Hand the rest of the line to the program that keeps models and packs, for this app's components."""
    if ("bundle", "create") in zip(args.arguments, args.arguments[1:]):
        raise Notice("cli.usage", "Use `setup bundle FOLDER --create`: it also puts the licenses into the bundle")
    words = [value for value in args.arguments if not value.startswith("-")]
    for folder in chosen_folders(words, "--reference" in args.arguments):
        resources.refuse_program_folder(folder)
    # What an earlier version installed must be known to it, before it moves, removes or downloads anything.
    found = components.Components(resources.default_home())
    # `use MODEL [FILE]` chooses a file, or forgets the choice.
    values = words[words.index("use") + 1:] if "use" in words else []
    choice, file, used = values[0] if values and values[0] in found.pinned else None, "".join(values[1:2]), None
    try:
        found.kit
        if choice and not file:
            used = found.used_file(choice)
        wanted = next((words[words.index(name) + 1:] for name in ("install", "repair") if name in words), None)
        if wanted is not None:
            found.before_download([word for word in wanted if word in found.features])
    except KitError as error:
        if error.key in ("store.busy", "location.offline"):  # The program would wait for the same, or download again.
            raise Notice(error.key, str(error), error.values) from error
        print(f"Earlier files were not taken over: {error}", file=sys.stderr)
    finally:
        found.close()  # The program may need to be the only one.
    try:
        program = str(components.kit_program())
    except KitError as error:
        raise Notice(error.key, str(error), error.values) from error
    code = subprocess.call([program, "--lock", str(setup.COMPONENTS), *args.arguments])
    if code:
        raise SystemExit(code)
    if choice:
        found.memory.user_chose(choice, file, used)
        found.file_chosen(choice)
    if "models" in words and any(pair in zip(words, words[1:]) for pair in (("locations", "set"), ("locations", "move"))):
        found.folder_chosen()


# ---------------------------------------------------------------- engine

def show_engine(args, session):
    return session.state["engine"]


def set_engine(args, session):
    names = {"engine": "engine", "vram_budget": "vram", "ram_budget": "ram", "spark": "spark", "api_provider": "provider",
             "api_address": "address", "api_publish": "publish_pictures"}
    given = {name: getattr(args, dest) for name, dest in names.items() if getattr(args, dest) is not None}
    if not given:
        raise ValueError("Give at least one setting to change")
    session.call("engine.select", **given)
    return session.state["engine"]


def install_tela(args, session):
    tela = session.state["engine"]["tela"]
    if tela["issue"]:
        raise Notice(tela["issue"]["key"], f"tela does not support {tela['gpu']}", tela["issue"]["values"])
    session.kit("install", feature=tela["feature"])
    return session.state["engine"]["tela"]


def api_key(args, session):
    if args.remove:
        key = ""
    elif os.environ.get(KEY_VARIABLE):
        key = os.environ[KEY_VARIABLE]
    elif sys.stdin.isatty():
        import getpass
        key = getpass.getpass("API key: ")
    else:
        key = sys.stdin.readline()
    if not key.strip() and not args.remove:
        raise ValueError(f"No key was given on stdin or in {KEY_VARIABLE}")
    session.call("api.key", provider=args.provider, key=key.strip())
    return {"providers": session.state["engine"]["api"]["providers"]}


def api_tools(args, session):
    session.kit("install", feature="video-tools")
    return session.state["engine"]["api"]


# ---------------------------------------------------------------- native ComfyUI, matting workshop

def native(args, session):
    session.wait_h3(native=True)
    url = session.call("native.open", **({"job": session.job(args.task)["id"]} if args.task else {}))
    report(url=url, note="ComfyUI runs until this command is stopped with Ctrl+C or SIGTERM")
    try:
        while not session.worker.ended:
            time.sleep(.5)
    except KeyboardInterrupt:
        pass
    session.call("native.resume")
    return {"url": url, "closed": True}


def update_matting(args, session):
    session.call("matting.update")
    return session.state["matting"]


def matting_path(args, session):
    return session.call("matting.path")


# ---------------------------------------------------------------- status, updates

def show_status(args):
    home = Path(args.home) if args.home else resources.default_home()
    return status.report(home, args.project)


def update(args, session):
    return session.call("update.check")


def add_commands(sub):
    g = group(sub, "library", "The online case library and your own saved cases", "library list")
    q = command(g, "list", list_library, "List the online cases and your saved cases", "library list --theme wuxia",
                project=False)
    q.add_argument("--theme", help="Only this theme from `filters` (`other` for the ones without)")
    q.add_argument("--motion", help="Only projects with this kind of motion from `filters`")
    q.add_argument("--search", help="Only names or summaries containing this text; also filters your saved cases")
    command(g, "refresh", refresh_library, "Ask slassgear.com for the current list", "library refresh", project=False)
    q = command(g, "open", open_library, "Start a project from the library, or open its finished example",
                "library open moon ./moon-project", project=False)
    q.add_argument("id", help="Project id from `library list`; with --mine the id or name of a saved case")
    q.add_argument("folder", nargs="?", type=path, help="Empty folder for the new project; created when missing")
    q.add_argument("--mine", action="store_true", help="Use one of your saved cases")
    q.add_argument("--example", action="store_true", help="Open the finished example instead; it is kept in the data folder")
    q.add_argument("--revision", type=int, help="Revision (default: the newest)")
    q.add_argument("--motions", choices=("recommended", "basic", "original"), default="recommended",
                   help="`basic` swaps the template's motions for walk, run and a breathing idle; the others keep them")
    q = command(g, "export", share, "Pack the project as a shareable ZIP", "library export ./out --author Me --license CC-BY-4.0")
    q.add_argument("folder", type=path, help="Folder for the ZIP")
    q.add_argument("--author", required=True, help="Author shown in the library")
    q.add_argument("--license", required=True, help="License of the content")
    q.add_argument("--id", help="Library id: lowercase letters, digits and hyphens")
    q.add_argument("--name", help="Name shown in the library (default: the project's)")
    q.add_argument("--summary", default="", help="Up to 360 characters")
    q.add_argument("--revision", type=int, help="Revision (default: the next one)")
    switch(q, "example", "Include the finished versions (default: when there are any)")
    q.add_argument("--include-video", action="store_true", help="Include reference videos; only with the right to share them")
    q = command(g, "save", save_case, "Keep the project as one of your cases, to start new projects from",
                "library save --name \"Knight base\"")
    q.add_argument("--name", help="Name of the case (default: the project's, or the replaced case's)")
    q.add_argument("--summary", help="Up to 360 characters (default: none, or the replaced case's)")
    switch(q, "with-results", "Keep the finished versions too, so the case also opens as an example (default: off, as in the app)")
    q.add_argument("--replace", metavar="CASE", help="Update this case saved from the same project instead of adding one")
    q = command(g, "import", import_case, "Add a .h3share.zip to your cases", "library import knight-r1.h3share.zip", project=False)
    q.add_argument("file", type=path, help="Share package exported by Rift Frame")
    q = command(g, "rename", rename_case, "Rename one of your cases", "library rename \"Knight base\" --name Knight", project=False)
    q.add_argument("case", help="Id or name of the saved case")
    q.add_argument("--name", required=True, help="New name")
    q.add_argument("--summary", help="New summary (default: keep it)")
    q = command(g, "remove", remove_case, "Delete one of your saved cases", "library remove Knight --yes", project=False,
                confirm="this deletes the saved case; projects made from it stay")
    q.add_argument("case", help="Id or name of the saved case")

    g = group(sub, "setup", "Prepare local generation: GPU runtime and model weights", "setup show")
    command(g, "show", show_setup, "Show what local generation has and lacks", "setup show", project=False)
    command(g, "check", check_setup, "Start H3 once and say whether it works", "setup check", project=False, h3=True)
    command(g, "online", online, "Download and install everything local generation lacks", "setup online --yes", project=False,
            confirm="this downloads the GPU runtime and about 50 GB of model weights")
    q = command(g, "sources", sources, "Show or change where downloads come from",
                "setup sources --models https://huggingface.co", project=False)
    q.add_argument("--models", metavar="URL", help="Use only this address for model weights (default: ModelScope, then hf-mirror, then Hugging Face)")
    q.add_argument("--runtime", metavar="URL", help="Use only this address for the GPU runtime (default: ModelScope, then a GitHub mirror and GitHub)")
    q.add_argument("--default", action="store_true", help="Go back to the automatic sources")
    q = command(g, "models", models, "Set the folder for weights, or download the missing ones", "setup models --folder /data/h3", project=False)
    q.add_argument("--folder", type=path, help="Folder with weights, or for new ones; the folders used so far are still read. All SG tools share this setting")
    q.add_argument("--download", action="store_true", help="Download the missing weights")
    q.add_argument("--yes", action="store_true", help="Confirm --download, about 50 GB")
    q = command(g, "optional-models", optional_models, "Get the extra models reference motions need",
                "setup optional-models --download reference-motion --yes", project=False)
    q.add_argument("--download", metavar="GROUP", help="Group from `setup show`")
    q.add_argument("--model", metavar="ID", help="One model of a group")
    q.add_argument("--file", type=path, help="Use this file for --model")
    q.add_argument("--default-folder", action="store_true", help="Look for --model in the weights folders again")
    q.add_argument("--yes", action="store_true", help="Confirm --download")
    q = command(g, "runtime", runtime, "Choose a local GPU runtime; not available in the packaged desktop version",
                "setup runtime --path ./h3-runtime", project=False)
    q.add_argument("--path", type=path, help="Runtime folder or its configuration JSON")
    q.add_argument("--auto", action="store_true", help="Forget the chosen one and look for it again")
    command(g, "pack", pack, "Install the released GPU runtime", "setup pack", project=False)
    q = command(g, "bundle", bundle, "Inspect an offline bundle, install it, or make one", "setup bundle /mnt/usb/rift-frame-offline --install", project=False)
    q.add_argument("file", type=path, help="Bundle folder, or the JSON file in it")
    what = q.add_mutually_exclusive_group()
    what.add_argument("--install", action="store_true", help="Install it")
    what.add_argument("--create", action="store_true", help="Make a bundle in this folder; what this computer lacks is downloaded into it")
    q.add_argument("--features", type=listed(FEATURES), help=f"With --create: only these of {', '.join(FEATURES)} (default: all)")
    q.add_argument("--in-place", action="store_true", help="Use the weights where they are instead of copying them")

    g = group(sub, "engine", "Choose what generates clips: ComfyUI, tela or a hosted H3 service", "engine show")
    command(g, "show", show_engine, "Show the engine, its limits and the hosted services", "engine show", project=False)
    q = command(g, "set", set_engine, "Change engine settings", "engine set --engine tela --vram 8gb", project=False)
    q.add_argument("--engine", choices=install.ENGINES, help="comfyui and tela run on this computer; api is a hosted service that "
                   "may charge for every clip")
    q.add_argument("--vram", choices=install.VRAM_BUDGETS, help="tela: GPU memory limit")
    q.add_argument("--ram", choices=tuple(install.RAM_BUDGETS),
                   help="tela: memory limit; auto uses 8gb on computers with less than 20 GB of memory")
    switch(q, "spark", "tela: faster sparse attention, less close to ComfyUI")
    q.add_argument("--provider", choices=tuple(h3_api.PROVIDERS), help="api: which service")
    q.add_argument("--address", metavar="URL", help="api: where the custom service listens; it speaks MiniMax's V2 API and "
                   f"runs on this computer (default: {install.API_ADDRESS})")
    switch(q, "publish-pictures", "api: agree that this service's uploads are publicly readable; ask the user first")
    command(g, "install-tela", install_tela, "Download and install the tela engine", "engine install-tela", project=False)
    q = command(g, "api-key", api_key, "Store the key of a hosted service",
                "engine api-key minimax < key.txt", project=False,
                description=f"Store the key of a hosted service. The key is read from {KEY_VARIABLE} or stdin, never from the "
                "command line, and is not printed.")
    q.add_argument("provider", choices=tuple(h3_api.PROVIDERS), help="Service the key belongs to")
    q.add_argument("--remove", action="store_true", help="Forget the stored key")
    command(g, "api-tools", api_tools, "Install the video tools hosted services need", "engine api-tools", project=False)

    g = group(sub, "native", "The ComfyUI behind local generation", "native open")
    q = command(g, "open", native, "Start ComfyUI's own editor and keep it running until stopped", "native open", h3=True)
    q.add_argument("--task", help="Load the workflow of this generation task")

    g = group(sub, "matting", "The matting workshop shipped with the desktop app", "matting path")
    command(g, "path", matting_path, "Show the folder and version of the workshop's web page", "matting path", project=False)
    command(g, "update", update_matting, "Update the workshop", "matting update", project=False)

    q = command(sub, "kakunouko", kakunouko, "Repair, move, check and clean models and packs, for all SG tools",
                "kakunouko locations move models /data/models", worker=False, home=False, project=False,
                description="The program that keeps weights, the GPU runtime, tela and FFmpeg. What follows is passed on as it is; "
                "nothing after it lists its commands.")
    q.add_argument("arguments", nargs=argparse.REMAINDER, metavar="...", help="Command for kakunouko")
    q = command(sub, "status", show_status, "Say who uses the data folder and what is waiting; works while others run",
                "status", worker=False)
    command(sub, "update", update, "Check for a newer Rift Frame", "update", project=False)

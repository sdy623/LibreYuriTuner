"""Collect only the SDK and teaching files. No captures, card data or board access."""
import argparse
import runpy
from pathlib import Path
import shutil
from zipfile import ZipFile, ZIP_DEFLATED

SRC = Path(__file__).resolve().parent
GUIDE = SRC.parents[2] / "LibreYuriTuner/station-guide"


def station_files():
    # Rebuild the reviewed public bundle before admitting any file. Never walk
    # the private tree or copy a user's EPG, even if one exists next to it.
    seed = runpy.run_path(str(GUIDE/"seed.py"))
    seed["audit"](GUIDE/"public")
    names = ["guide.py", "USAGE.md"] + ["public/"+name for name in seed["bundle"]()]
    return {"StationGuide/"+name: GUIDE/name for name in names}


def collect(client_only=False, english=False):
    names = ["tuner.py"] + ["yurituner/" + module + ".py" for module in
                            ("__init__", "__main__", "client", "lab", "spectrum", "transport", "carousel", "dish")]
    if not client_only:
        names.extend(["ReceiverLab-en.ipynb", "LibreYuriTuner-PL-en.png", "yurituner/pl.py",
                      "yurituner/studio.py", "yurituner/training.py"])
        names.extend(["MEDIA.md", "yurituner/media.py", "yurituner/local_ca.py", "yurituner/tvtest_out.py"])
        names.extend("yurituner/player/"+asset for asset in (
            "index.html", "player.css", "player.js", "hls.light.min.js", "hls.LICENSE", "LICENSE.APACHE"))
        if not english:
            names.extend(["ReceiverLab-zh.ipynb", "DISH.md", "SPECTRUM.md", "TRANSPORT.md"])
    files = {name: SRC / name for name in names}
    if not client_only:
        files.update(station_files())
        files["yurituner/stations.py"] = SRC/"yurituner/stations.py"
        files["yurituner/_si.py"] = GUIDE/"si.py"
        for module in ("broadcast", "captions"):
            files["yurituner/"+module+".py"] = SRC/"yurituner"/(module+".py")
    files["yurituner/_psi.py"] = SRC.parent / "tuner/psi.py"
    if english:
        docs = SRC.parents[2] / "LibreYuriTuner/docs"
        files["LICENSE"] = docs.parents[1] / "LICENSE"
        for name in ("README.md", "LibreYuriTuner-PL-en.drawio", "LibreYuriTuner-PL-en.pdf"):
            files[name] = docs / name
    for src in files.values():
        if not src.is_file():
            raise FileNotFoundError(src)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New .zip or a directory with no SDK files")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--client-only", action="store_true")
    mode.add_argument("--guide-only", action="store_true", help="Public PS data + read-only queries")
    mode.add_argument("--english", action="store_true", help="PL lab with editable diagram and PDF")
    args = parser.parse_args()
    files = station_files() if args.guide_only else collect(args.client_only, args.english)
    prefix = "" if args.guide_only else "ReceiverLab/"
    dest = args.destination
    if dest.suffix == ".zip":
        with ZipFile(dest, "x", compression=ZIP_DEFLATED) as archive:
            for name, path in files.items():
                archive.write(path, prefix + name)
        with ZipFile(dest) as archive:
            for name, path in files.items():
                if archive.read(prefix + name) != path.read_bytes():
                    raise ValueError(name)
    else:
        if (dest / "StationGuide").exists() or (dest / "yurituner").exists() or any((dest / name).exists() for name in files):
            raise FileExistsError(dest)
        for name, path in files.items():
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest / name)
    print(dest.resolve())


if __name__ == "__main__":
    main()
